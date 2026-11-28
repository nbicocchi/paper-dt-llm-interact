import json
from pathlib import Path
import tempfile
import unittest

from lab.export import collect_run, export, token_counts


class ExportTests(unittest.TestCase):
    def test_architectures_planners_and_prompt_revisions_are_not_merged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, architecture, planner, version in (
                    ("direct", "direct", None, None),
                    ("external", "orchestrated", "external", "0.3"),
                    ("self", "orchestrated", "self", "0.3"),
                    ("self-other-revision", "orchestrated", "self", "test-other")):
                run = root / name
                raw = run / "001-a-tools/raw"
                raw.mkdir(parents=True)
                config = {"model": "mock", "generation": {"seed": 42},
                          "architecture": architecture}
                agent = {"status": "orchestration_error" if planner else "delivered",
                         "steps": [], "architecture": architecture}
                if planner:
                    config["orchestration"] = {"planner": planner}
                    agent.update(planner=planner, orchestration_prompt_version=version,
                                 phases=[{"id": "planner" if planner == "self" else "read"}])
                (run / "manifest.json").write_text(json.dumps({
                    "trial_format": "trace-raw-2", "selection": {"tasks": ["a"]}}))
                (run / "effective-config.json").write_text(json.dumps(config))
                (run / "tasks.json").write_text('{"version":"current-test-catalogue"}')
                (run / "schedule.json").write_text('[[0,"a","tools"]]')
                (raw / "result.json").write_text(json.dumps({
                    "state": "completed", "agent": agent, "checks": {"pass": not planner}}))
            rows, errors = export(root, root / "analysis")
            self.assertEqual(errors, [])
            self.assertEqual(len(rows), 4)
            by_name = {row["run_id"]: row for row in rows}
            self.assertEqual(by_name["self"]["failure_stage"], "planning")
            self.assertEqual(by_name["external"]["failure_stage"], "subtask_execution")
            self.assertEqual(by_name["self"]["orchestration_prompt_version"], "0.3")
            self.assertEqual(by_name["direct"]["architecture"], "direct")
            self.assertIsNone(by_name["direct"]["planner"])
            self.assertTrue(all(r["task_catalogue_version"] == "current-test-catalogue" for r in rows))
            report = (root / "analysis/report.md").read_text()
            self.assertIn("orchestration_prompt_version", report)
            self.assertEqual(sum(line.startswith("| original |") for line in report.splitlines()), 4)

    def test_scheduled_failures_and_missing_results_remain_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "run"
            run.mkdir()
            (run / "manifest.json").write_text(json.dumps({
                "trial_format": "trace-raw-2",
                "selection": {"tasks": ["a", "b", "c"],
                              "command": "pilot", "scenario": "winter_evening",
                              "request_form": "conversational"}}))
            (run / "effective-config.json").write_text(json.dumps({
                "model": "mock", "generation": {"seed": 42}}))
            (run / "schedule.json").write_text(json.dumps(
                [[0, "a", "tools"], [0, "b", "tools"], [0, "c", "tools"]]))
            successful = run / "001-a-tools/raw"
            successful.mkdir(parents=True)
            (successful / "result.json").write_text(json.dumps({
                "state": "completed",
                "agent": {"status": "delivered", "steps": [], "seconds": 2},
                "checks": {"pass": True, "diagnostic_task_correct": True}}))
            failed = run / "002-b-tools/raw"
            failed.mkdir(parents=True)
            (failed / "infrastructure-error.json").write_text(json.dumps(
                {"infrastructure_error": "deliberate", "seconds": 3}))
            (failed / "result.json").write_text(json.dumps({
                "state": "completed",
                "agent": {"status": "delivered", "steps": [], "seconds": 1},
                "checks": {"pass": True, "strict_task_pass": True,
                           "strict_task_correct": True, "diagnostic_task_correct": True}}))
            rows, index = collect_run(run)
            self.assertEqual(index["scheduled"], 3)
            self.assertEqual(index["infrastructure_errors"], 1)
            self.assertEqual(index["unfinished"], 1)
            self.assertEqual(rows[0]["request_form"], "conversational")
            self.assertEqual(rows[0]["scenario"], "winter_evening")
            self.assertIsNone(rows[2]["diagnostic_task_correct"])
            self.assertFalse(rows[1]["pass"])
            self.assertFalse(rows[1]["strict_task_pass"])
            self.assertIsNone(rows[1].get("strict_task_correct"))
            output = root / "analysis"
            exported, errors = export(root, output)
            self.assertEqual(len(exported), 3)
            self.assertEqual(errors, [])
            self.assertIn("1", (output / "report.md").read_text())
            with self.assertRaises(FileExistsError):
                export(root, output)

    def test_partial_snapshot_is_not_a_completed_trial(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.json").write_text(
                '{"trial_format":"trace-raw-2","selection":{"tasks":["a"]}}')
            (root / "effective-config.json").write_text(
                '{"model":"mock","generation":{"seed":42}}')
            (root / "schedule.json").write_text('[[0,"a","tools"]]')
            raw = root / "001-a-tools/raw"
            raw.mkdir(parents=True)
            (raw / "result.json").write_text(json.dumps({
                "state": "in_progress", "agent": {"status": "delivered", "steps": []}}))
            rows, index = collect_run(root)
            self.assertEqual(rows[0]["status"], "scheduled_unfinished")
            self.assertFalse(rows[0]["strict_task_pass"])
            self.assertEqual(index["saved_results"], 0)
            self.assertEqual(index["unfinished"], 1)

    def test_old_layout_is_rejected_instead_of_counted_as_unfinished(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.json").write_text("{}")
            (root / "schedule.json").write_text("[]")
            with self.assertRaisesRegex(ValueError, "Unsupported trial format"):
                collect_run(root)

    def test_missing_token_usage_is_not_zero_and_totals_include_reasoning(self):
        self.assertEqual(token_counts({"generations": [{}]}, "lmstudio"), {})
        counts = token_counts({"generations": [
            {"usage": {"prompt_tokens": 10, "completion_tokens": 8,
                       "completion_tokens_details": {"reasoning_tokens": 3}}},
            {"usage": {"prompt_tokens": 20, "completion_tokens": 9,
                       "completion_tokens_details": {"reasoning_tokens": 2}}},
        ]}, "lmstudio")
        self.assertEqual(counts, {"prompt_tokens": 30, "completion_tokens": 17,
                                  "reasoning_tokens": 5})
        self.assertEqual(token_counts({"generations": [
            {"usage": {"completion_tokens": 8}}, {}]}, "lmstudio"), {})
