"""Offline CLI selection, fail-fast validation and source-archive checks."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lab.runner import file_hashes, main
from lab.configuration import ROOT, load_experiment

EXPERIMENT = str(ROOT / "config/experiment-building-gemma4-12b.json")


class RunnerTests(unittest.TestCase):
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

    @patch("lab.runner.preflight", return_value={})
    def test_preflight_resolves_model_and_default_or_overridden_physical_scenario(self, preflight):
        for override, start in (([], 604800), (["--scenario", "configured"], 604800),
                                (["--scenario", "hot_afternoon"], 19153800)):
            with self.subTest(override=override), \
                    patch("sys.argv", ["runner", "preflight", "--config", EXPERIMENT, *override]), \
                    contextlib.redirect_stdout(io.StringIO()):
                main()
            preflight.assert_called_once()
            config = preflight.call_args.args[0]
            self.assertEqual(config["model"], "google/gemma-4-12b-qat")
            self.assertEqual(config["backend"], "lmstudio")
            self.assertEqual(config["scenario_start"], start)
            self.assertEqual(config["history_steps"] * config["step_seconds"], 3600)
            preflight.reset_mock()

    @patch("lab.runner.preflight")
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

    @patch("lab.runner.preflight")
    def test_unknown_task_ids_are_rejected_before_services(self, preflight):
        with patch("sys.argv", ["runner", "pilot", "--config", EXPERIMENT, "--tasks", "setpoint"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main()
        self.assertEqual(error.exception.code, 2)
        preflight.assert_not_called()

    @patch("lab.runner.preflight")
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

    @patch("lab.runner.preflight")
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
