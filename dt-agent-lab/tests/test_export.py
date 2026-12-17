import json
from pathlib import Path
import tempfile
import unittest

from lab.reporting.export import collect_run, export, token_counts
from lab.config.scheduling import make_schedule


class ExportTests(unittest.TestCase):
    def test_requires_run_metadata(self):
        config = {"backend": "lmstudio", "architecture": "direct",
                  "model": "mock", "generation": {"seed": 42}}
        selection = {"tasks": ["a"], "scenario": "configured",
                     "purpose": "development", "request_form": "direct"}
        cases = [(section, field) for section, fields in (
            ("config", ("backend", "architecture")),
            ("selection", ("purpose", "request_form"))) for field in fields]
        for section, field in cases:
            with self.subTest(section=section, field=field), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                current_config, current_selection = dict(config), dict(selection)
                target = current_config if section == "config" else current_selection
                del target[field]
                (root / "manifest.json").write_text(json.dumps({
                    "trial_format": "trace-raw-3", "selection": current_selection}))
                (root / "effective-config.json").write_text(json.dumps(current_config))
                (root / "schedule.json").write_text(json.dumps(
                    make_schedule(["a"], {"a": ["current"]}, ["tools"], 1)))
                with self.assertRaises((ValueError, KeyError)):
                    collect_run(root)

    def test_rejects_removed_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, architecture in (
                    ("direct", "direct"), ("removed", "orchestrated")):
                run = root / name
                raw = run / "001-a-tools-c-current/raw"
                raw.mkdir(parents=True)
                config = {"backend": "lmstudio", "model": "mock", "generation": {"seed": 42},
                          "architecture": architecture}
                agent = {"status": "delivered",
                         "steps": [], "architecture": architecture}
                (run / "manifest.json").write_text(json.dumps({
                    "trial_format": "trace-raw-3", "selection": {
                        "tasks": ["a"], "scenario": "configured", "purpose": "development",
                        "request_form": "direct"}}))
                (run / "effective-config.json").write_text(json.dumps(config))
                (run / "tasks.json").write_text('{"version":"current-test-catalogue"}')
                (run / "schedule.json").write_text(json.dumps(make_schedule(["a"], {"a": ["current"]}, ["tools"], 1)))
                (raw / "result.json").write_text(json.dumps({
                    "state": "completed", "agent": agent, "checks": {"pass": True}}))
            rows, errors = export(root, root / "analysis")
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0]["run_id"], "removed")
            self.assertIn("Only direct", errors[0]["error"])
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["architecture"], "direct")
            self.assertEqual(rows[0]["task_catalogue_version"], "current-test-catalogue")
            report = (root / "analysis/report.md").read_text()
            self.assertEqual(sum(line.startswith("| original |") for line in report.splitlines()), 1)

    def test_scheduled_failures_and_missing_results_remain_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "run"
            run.mkdir()
            (run / "manifest.json").write_text(json.dumps({
                "trial_format": "trace-raw-3",
                "selection": {"tasks": ["a", "b", "c"],
                              "command": "pilot", "scenario": "hot_afternoon",
                              "request_form": "conversational", "purpose": "development"}}))
            (run / "effective-config.json").write_text(json.dumps({
                "backend": "lmstudio", "architecture": "direct",
                "model": "mock", "generation": {"seed": 42}}))
            (run / "schedule.json").write_text(json.dumps(
                make_schedule(["a", "b", "c"], {t: ["current"] for t in ("a", "b", "c")}, ["tools"], 1)))
            successful = run / "001-a-tools-c-current/raw"
            successful.mkdir(parents=True)
            (successful / "result.json").write_text(json.dumps({
                "state": "completed",
                "agent": {"status": "delivered", "steps": [], "seconds": 2},
                "checks": {"pass": True, "diagnostic_task_correct": True}}))
            failed = run / "002-b-tools-c-current/raw"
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
            self.assertEqual(rows[0]["scenario"], "hot_afternoon")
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
                '{"trial_format":"trace-raw-3","selection":{"tasks":["a"],"scenario":"configured",'
                '"purpose":"development","request_form":"direct"}}')
            (root / "effective-config.json").write_text(
                '{"backend":"lmstudio","architecture":"direct","model":"mock","generation":{"seed":42}}')
            (root / "schedule.json").write_text(json.dumps(make_schedule(["a"], {"a": ["current"]}, ["tools"], 1)))
            raw = root / "001-a-tools-c-current/raw"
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

    def test_missing_scenario_is_not_silently_labelled_configured(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/"manifest.json").write_text('{"trial_format":"trace-raw-3","selection":{}}')
            (root/"effective-config.json").write_text('{"architecture":"direct"}')
            (root/"schedule.json").write_text("[]")
            with self.assertRaisesRegex(ValueError, "explicit scenario"):
                collect_run(root)

    def test_different_scenarios_or_preparations_are_not_merged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, scenario, start in (
                    ("cold", "configured", 604800),
                    ("hot", "hot_afternoon", 19153800),
                    ("custom", "configured", 123456)):
                run = root/name
                run.mkdir()
                (run/"manifest.json").write_text(json.dumps({
                    "trial_format": "trace-raw-3", "selection": {
                        "tasks": ["a"], "scenario": scenario, "purpose": "development",
                        "request_form": "direct"}}))
                (run/"effective-config.json").write_text(json.dumps({
                    "backend": "lmstudio", "architecture": "direct",
                    "model": "mock", "generation": {"seed": 42}, "case": "bestest_hydronic_heat_pump",
                    "scenario_start": start, "warmup_seconds": 86400, "history_steps": 12, "step_seconds": 300}))
                (run/"schedule.json").write_text(json.dumps(
                    make_schedule(["a"], {"a": ["current"]}, ["tools"], 1)))
            rows, errors = export(root, root/"analysis")
            self.assertEqual(errors, [])
            self.assertEqual({r["scenario_start"] for r in rows}, {604800, 19153800, 123456})
            report = (root/"analysis/report.md").read_text()
            self.assertEqual(sum(line.startswith("| original |") for line in report.splitlines()), 3)

    def test_wire_profiles_stay_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in ("native", "mistral_nemo"):
                run = root / profile
                run.mkdir()
                (run / "manifest.json").write_text(json.dumps({
                    "trial_format": "trace-raw-3",
                    "selection": {"tasks": ["a"], "scenario": "configured",
                                  "purpose": "development", "request_form": "direct"}}))
                (run / "effective-config.json").write_text(json.dumps({
                    "backend": "lmstudio", "architecture": "direct",
                    "model": "mock", "generation": {"seed": 42},
                    **({"lmstudio_profile": profile} if profile != "native" else {})}))
                (run / "schedule.json").write_text(json.dumps(
                    make_schedule(["a"], {"a": ["current"]}, ["tools"], 1)))
            rows, errors = export(root, root / "analysis")
            self.assertEqual(errors, [])
            self.assertEqual({r["lmstudio_profile"] for r in rows}, {"native", "mistral_nemo"})
            report = (root / "analysis/report.md").read_text()
            self.assertEqual(sum(line.startswith("| original |") for line in report.splitlines()), 2)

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
