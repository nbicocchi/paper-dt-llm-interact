"""Offline CLI/source-archive checks for the reorganized laboratory."""
import contextlib
import io
import unittest
from unittest.mock import patch

from lab.runner import file_hashes, main
from lab.configuration import ROOT

EXPERIMENT = str(ROOT / "config/experiment-building-nemotron3-nano-4b.json")


class RunnerTests(unittest.TestCase):
    def test_source_archive_uses_only_current_paths(self):
        hashes = file_hashes()
        for path in ("config/experiment-building-nemotron3-nano-4b.json",
                     "config/experiment-building-orchestrated-self-gemma4-12b.json",
                     "config/tasks_all.json", "config/task_minimal.json", "config/scenarios.json",
                     "dt/pom.xml", "dt/src/main/java/local/lab/BuildingTwin.java"):
            self.assertIn(path, hashes)
        for removed in ("config.json", "dependencies.lock.json", "pom.xml"):
            self.assertNotIn(removed, hashes)
        self.assertFalse(any(path.startswith(("configs/", "benchmark/", "docs/")) for path in hashes))

    @patch("lab.runner.preflight", return_value={})
    def test_preflight_resolves_explicit_model_from_single_file(self, preflight):
        with patch("sys.argv", ["runner", "preflight", "--config", EXPERIMENT]):
            with contextlib.redirect_stdout(io.StringIO()):
                main()
        config = preflight.call_args.args[0]
        self.assertEqual(config["model"], "nvidia/nemotron-3-nano-4b")
        self.assertEqual(config["backend"], "lmstudio")

    @patch("lab.runner.preflight")
    def test_unknown_model_and_invalid_repetition_fail_before_contacting_services(self, preflight):
        for argv in (["runner", "pilot"],
                     ["runner", "pilot", "--config", EXPERIMENT, "--model", "unknown"],
                     ["runner", "pilot", "--config", EXPERIMENT,
                      "--request-form", "direct", "--repetitions", "0"]):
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
