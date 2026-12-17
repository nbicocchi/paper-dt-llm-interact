"""Offline CLI selection, fail-fast validation and source-archive checks."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lab.execution.runner import file_hashes, main
from lab.config.configuration import ROOT, load_experiment

EXPERIMENT = str(ROOT / "config/experiment-building-gemma4-12b.json")


class RunnerTests(unittest.TestCase):
    def test_run_owns_one_model_session(self):
        for outcome in ("completed", "failed", "interrupted", "load_failed", "smoke"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as temporary:
                output = Path(temporary) / "run"
                events = []

                @contextlib.contextmanager
                def session(config, directory):
                    self.assertEqual(directory, output)
                    events.append("load")
                    if outcome == "load_failed":
                        raise RuntimeError("load failed")
                    config["model"] = "owned-instance"
                    try:
                        yield
                    finally:
                        events.append("unload")

                def trial(config, test_id, task, variant, rep, directory, **kwargs):
                    events.append(variant)
                    if outcome != "smoke":
                        self.assertEqual(config["model"], "owned-instance")
                    if outcome == "interrupted":
                        raise KeyboardInterrupt()
                    if outcome == "failed":
                        raise RuntimeError("trial failed")
                    raw = directory / "raw"
                    raw.mkdir(parents=True)
                    (raw / "task.json").write_text(json.dumps({
                        "ground_truth_before": {}, "ground_truth_history": {},
                        "parameters": {}}))
                    return {"task_id": task, "condition_id": kwargs["condition_id"],
                            "variant": variant, "repetition": rep, "checks": {"pass": True}}

                command = "smoke" if outcome == "smoke" else "pilot"
                argv = ["runner", command, "--config", EXPERIMENT,
                        "--tasks", "building.signed_snapshot", "--variants", "code", "tools",
                        "--repetitions", "1",
                        "--output", str(output)]
                with patch("sys.argv", argv), \
                        patch("lab.execution.runner.preflight", return_value={"source_sha256": {}}), \
                        patch("lab.execution.runner.shutil.copyfile"), \
                        patch("lab.execution.runner.select_case", return_value="test-id"), \
                        patch("lab.execution.runner.stop_case", return_value="OK") as stop, \
                        patch("lab.execution.runner.model_session", side_effect=session) as lifecycle, \
                        patch("lab.execution.runner.run_task", side_effect=trial), \
                        contextlib.redirect_stdout(io.StringIO()):
                    if outcome == "interrupted":
                        with self.assertRaises(KeyboardInterrupt):
                            main()
                    elif outcome == "load_failed":
                        with self.assertRaisesRegex(RuntimeError, "load failed"):
                            main()
                    else:
                        main()
                stop.assert_called_once()
                if outcome == "smoke":
                    lifecycle.assert_not_called()
                    self.assertEqual(events, ["reference"])
                    continue
                lifecycle.assert_called_once()
                expected = ["load", "code", "tools", "unload"]
                if outcome == "interrupted":
                    expected = ["load", "code", "unload"]
                    self.assertTrue((output / "interrupted.json").exists())
                if outcome == "load_failed":
                    expected = ["load"]
                self.assertEqual(events, expected)
                manifest = json.loads((output / "manifest.json").read_text())
                self.assertEqual(manifest["execution_policy"]["model_session_scope"], "run")

    def test_source_archive_includes_current_inputs_and_excludes_generated_material(self):
        hashes = file_hashes()
        for path in ("config/experiment-building-gemma4-12b.json",
                     "config/experiment-building-qwen3-14b.json",
                     "config/tasks_all.json", "config/scenarios.json",
                     "dt/pom.xml", "dt/src/main/java/local/lab/BuildingTwin.java"):
            self.assertIn(path, hashes)
        self.assertTrue(all((ROOT/path).is_file() for path in hashes))
        self.assertFalse(any(path.startswith(("results/", "analysis/", "dt/target/")) for path in hashes))
        self.assertTrue(all(len(value) == 64 for value in hashes.values()))

    @patch("lab.execution.runner.preflight", return_value={})
    def test_preflight_resolves_model_and_default_or_overridden_physical_scenario(self, preflight):
        for override, start in (([], 604800), (["--scenario", "configured"], 604800),
                                (["--scenario", "hot_afternoon"], 19153800)):
            with self.subTest(override=override), \
                    patch("sys.argv", ["runner", "preflight", "--config", EXPERIMENT, *override]), \
                    contextlib.redirect_stdout(io.StringIO()):
                main()
            preflight.assert_called_once()
            config = preflight.call_args.args[0]
            self.assertEqual(config["model"], "google/gemma-4-12b")
            self.assertEqual(config["backend"], "lmstudio")
            self.assertEqual(config["scenario_start"], start)
            self.assertEqual(config["history_steps"] * config["step_seconds"], 3600)
            preflight.reset_mock()

    @patch("lab.execution.runner.preflight")
    def test_unknown_model_and_invalid_repetition_fail_before_contacting_services(self, preflight):
        for argv in (["runner", "pilot"],
                     ["runner", "pilot", "--config", EXPERIMENT, "--scenario", "configured", "--model", "unknown"],
                     ["runner", "pilot", "--config", EXPERIMENT,
                       "--scenario", "configured", "--request-form", "direct", "--repetitions", "0"]):
            with patch("sys.argv", argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 2)
        preflight.assert_not_called()

    @patch("lab.execution.runner.preflight")
    def test_unknown_task_ids_are_rejected_before_services(self, preflight):
        with patch("sys.argv", ["runner", "pilot", "--config", EXPERIMENT, "--tasks", "setpoint"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main()
        self.assertEqual(error.exception.code, 2)
        preflight.assert_not_called()

    @patch("lab.execution.runner.preflight")
    def test_multiscenario_requires_explicit_selection_before_services(self, preflight):
        experiment = load_experiment(EXPERIMENT)
        experiment["selection"]["scenarios"] = ["configured", "hot_afternoon"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"experiment.json"
            path.write_text(json.dumps(experiment))
            for command in ("preflight", "smoke", "pilot"):
                stderr = io.StringIO()
                with patch("sys.argv", ["runner", command, "--config", str(path)]), \
                        contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit):
                    main()
                self.assertIn("Choose one scenario", stderr.getvalue())
        preflight.assert_not_called()

    @patch("lab.execution.runner.preflight")
    def test_insufficient_history_is_rejected_before_services(self, preflight):
        experiment = load_experiment(EXPERIMENT)
        experiment["runtime"]["history_steps"] = 3
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"experiment.json"
            path.write_text(json.dumps(experiment))
            stderr = io.StringIO()
            with patch("sys.argv", ["runner", "pilot", "--config", str(path),
                                    "--scenario", "hot_afternoon"]), \
                    contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit):
                main()
            self.assertIn("Insufficient prepared history", stderr.getvalue())
        preflight.assert_not_called()
