"""Offline CLI/source-archive checks for the reorganized laboratory."""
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
    def test_source_archive_uses_only_current_paths(self):
        hashes = file_hashes()
        for path in ("config/experiment-building-gemma4-12b.json",
                     "config/experiment-building-orchestrated-self-gemma4-12b.json",
                     "config/tasks_all.json", "config/scenarios.json",
                     "dt/pom.xml", "dt/src/main/java/local/lab/BuildingTwin.java"):
            self.assertIn(path, hashes)
        for removed in ("config.json", "dependencies.lock.json", "pom.xml"):
            self.assertNotIn(removed, hashes)
        self.assertFalse(any(path.startswith(("configs/", "benchmark/", "docs/")) for path in hashes))

    @patch("lab.runner.preflight", return_value={})
    def test_preflight_resolves_explicit_model_from_single_file(self, preflight):
        with patch("sys.argv", ["runner", "preflight", "--config", EXPERIMENT,
                                "--scenario", "configured"]):
            with contextlib.redirect_stdout(io.StringIO()):
                main()
        config = preflight.call_args.args[0]
        self.assertEqual(config["model"], "google/gemma-4-12b-qat")
        self.assertEqual(config["backend"], "lmstudio")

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

    @patch("lab.runner.preflight", return_value={})
    def test_hot_scenario_is_resolved_before_preflight(self, preflight):
        with patch("sys.argv", ["runner", "preflight", "--config", EXPERIMENT,
                                "--scenario", "hot_afternoon"]), contextlib.redirect_stdout(io.StringIO()):
            main()
        effective = preflight.call_args.args[0]
        self.assertEqual(effective["scenario_start"], 19153800)
        self.assertEqual(effective["history_steps"] * effective["step_seconds"], 3600)

    @patch("lab.runner.preflight")
    def test_multiscenario_requires_explicit_selection_before_services(self, preflight):
        for command in ("preflight", "smoke", "pilot"):
            stderr = io.StringIO()
            with patch("sys.argv", ["runner", command, "--config", EXPERIMENT]), \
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
