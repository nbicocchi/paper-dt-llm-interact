import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lab.export import collect_run
from lab.reanalyse import reanalyse


class ReanalysisTests(unittest.TestCase):
    @patch("lab.reanalyse.file_hashes", return_value={})
    def test_reanalysis_preserves_orchestration_failure_metadata(self, hashes):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.make_original(root)
            config_path = source / "effective-config.json"
            config = json.loads(config_path.read_text())
            config.update(architecture="orchestrated", orchestration={"planner": "self"})
            config_path.write_text(json.dumps(config))
            path = source / "001-t-claims-c-current/raw/result.json"
            record = json.loads(path.read_text())
            record["agent"].update(
                architecture="orchestrated", planner="self",
                orchestration_prompt_version="1.0", status="orchestration_error",
                phases=[{"id": "planner", "state": "orchestration_error"}],
                attempts=[])
            path.write_text(json.dumps(record))
            rows = reanalyse(source, root / "analysis")
            self.assertEqual(rows[0]["orchestration"]["failure_stage"], "planning")
            exported, _ = collect_run(root / "analysis")
            self.assertEqual(exported[0]["failure_stage"], "planning")
            self.assertEqual(exported[0]["orchestration_prompt_version"], "1.0")
            self.assertFalse(exported[0]["pass"])

    def make_original(self, root):
        source = root / "example__original"
        source.mkdir()
        def save(path, value):
            path.write_text(json.dumps(value))
        save(source / "manifest.json", {"trial_format": "trace-raw-3",
             "evaluation_protocol": "3.0", "selection": {
                 "command": "pilot", "scenario": "configured", "tasks": ["t", "failed", "unfinished"]}})
        save(source / "effective-config.json", {
            "model": "mock", "generation": {"seed": 42}, "step_seconds": 300})
        save(source / "schedule.json", [
            dict(repetition=0, task_id=t, condition_id="current", variant=v)
            for t, v in (("t", "claims"), ("failed", "tools"), ("unfinished", "tools"))])
        case = source / "001-t-claims-c-current/raw"
        case.mkdir(parents=True)
        before = {"oveTSet_activate": [0], "oveTSet_u": [294.15]}
        save(case / "task.json", {
            "id": "t", "prompt": "Read t", "expected": {"t": 18},
            "action_values": [], "tolerance": 0.02, "ground_truth_before": before,
            "condition_id": "current", "parameters": {}, "answer_types": {"t": "number"},
            "numeric_tolerances": {"t": .02}, "required_attempts": 0})
        raw = '{"answers":{"t":18},"meta":1,"meta":2}'
        save(case / "result.json", {
            "task_id": "t", "variant": "claims", "repetition": 0, "state": "completed",
            "agent": {"status": "delivered", "variant": "claims", "answer": json.loads(raw),
                      "attempts": [{"raw": raw}], "claims": [], "steps": [],
                      "seconds": 1, "retries": 0},
            "checks": {"pass": True}, "actions": [], "ground_truth_after": before})
        failed = source / "002-failed-tools-c-current/raw"
        failed.mkdir(parents=True)
        save(failed / "infrastructure-error.json", {
            "infrastructure_error": "deliberate", "checks": {"pass": False}})
        return source

    @patch("lab.reanalyse.file_hashes", return_value={})
    def test_reanalysis_corrects_duplicate_score_without_mutating_originals(self, hashes):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.make_original(root)
            before = {str(path.relative_to(source)): path.read_bytes()
                      for path in source.rglob("*") if path.is_file()}
            output = root / "reanalysis"
            rows = reanalyse(source, output)
            self.assertEqual(len(rows), 3)
            self.assertFalse(rows[0]["checks"]["strict_task_pass"])
            self.assertTrue(rows[0]["checks"]["response_delivered"])
            self.assertEqual(rows[2]["agent_status"], "scheduled_unfinished")
            assessment = json.loads((output / "001-t-claims-c-current/raw/assessment.json").read_text())
            self.assertTrue(assessment["original_checks"]["pass"])
            self.assertEqual(json.loads((output / "001-t-claims-c-current/raw/task.json").read_text())["tolerance"], 0.02)
            self.assertTrue((output / "001-t-claims-c-current/trace.md").exists())
            after = {str(path.relative_to(source)): path.read_bytes()
                     for path in source.rglob("*") if path.is_file()}
            self.assertEqual(before, after)
            exported, index = collect_run(output)
            self.assertFalse(exported[0]["pass"])
            self.assertEqual(exported[0]["evaluation_protocol"], "3.0")
            self.assertEqual(exported[0]["evaluation_kind"], "offline_reanalysis")
            self.assertIsNotNone(exported[0]["assessment_path"])
            self.assertEqual(index["infrastructure_errors"], 1)
            self.assertEqual(index["unfinished"], 1)
            with self.assertRaises(FileExistsError):
                reanalyse(source, output)

    def test_in_place_nested_and_parent_outputs_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.make_original(root)
            for output in (source, source / "nested", root):
                with self.subTest(output=output), self.assertRaises(ValueError):
                    reanalyse(source, output)

    def test_reanalysis_is_not_silently_treated_as_an_original_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.make_original(root)
            (source / "manifest.json").write_text('{"kind":"offline_reanalysis"}')
            output = root / "second-reanalysis"
            with self.assertRaisesRegex(ValueError, "original run"):
                reanalyse(source, output)
            self.assertFalse(output.exists())

    @patch("lab.reanalyse.file_hashes", return_value={})
    def test_in_progress_trial_is_not_rescored(self, hashes):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.make_original(root)
            path = source / "001-t-claims-c-current/raw/result.json"
            record = json.loads(path.read_text())
            record["state"] = "in_progress"
            path.write_text(json.dumps(record))
            output = root / "reanalysis"
            rows = reanalyse(source, output)
            self.assertEqual(rows[0]["agent_status"], "scheduled_unfinished")
            self.assertFalse((output / "001-t-claims-c-current/raw/assessment.json").exists())
            self.assertIn("Prova non completata",
                          (output / "001-t-claims-c-current/trace.md").read_text())
            exported, index = collect_run(output)
            self.assertEqual(index["unfinished"], 2)
            self.assertFalse(exported[0]["strict_task_pass"])
