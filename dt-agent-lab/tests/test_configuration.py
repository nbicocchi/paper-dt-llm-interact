import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from lab.config.configuration import (
    ROOT, catalogue_path, choose, load_config, load_experiment, result_name, runtime_config,
)
from pydantic import ValidationError

EXPERIMENT = ROOT / "config/experiment-building-gemma4-12b.json"


class ConfigurationTests(unittest.TestCase):
    def test_runtime_requires_identity(self):
        for field in ("architecture", "backend"):
            experiment = json.loads(EXPERIMENT.read_text())
            del experiment["runtime"][field]
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaises(ValidationError):
                    load_experiment(path)

    def test_explicit_claim_variants(self):
        original = json.loads(EXPERIMENT.read_text())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiment.json"
            for variants in (["code+claims"], ["tools+claims"]):
                original["selection"]["variants"] = variants
                path.write_text(json.dumps(original))
                self.assertEqual(load_experiment(path)["selection"]["variants"], variants)
            original["selection"]["variants"] = ["claims"]
            path.write_text(json.dumps(original))
            with self.assertRaisesRegex(ValueError, "Unknown variants"):
                load_experiment(path)

    def test_schema_preserves_input(self):
        original = json.loads(EXPERIMENT.read_text())
        self.assertEqual(load_experiment(EXPERIMENT), original)
        original = json.loads(
            (ROOT / "config/experiment-building-nemotron-nano-12b-v2.json").read_text())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiment.json"
            path.write_text(json.dumps(original))
            self.assertEqual(load_experiment(path), original)

    def test_schema_never_coerces(self):
        for section, key, value in (
                ("generation", "seed", "42"),
                ("generation", "temperature", True),
                ("generation", "num_ctx", 8192.0),
                ("runtime", "task_timeout_seconds", "450"),
                ("selection", "repetitions", True)):
            experiment = json.loads(EXPERIMENT.read_text())
            target = experiment["runtime"]["generation"] if section == "generation" else experiment[section]
            target[key] = value
            with self.subTest(key=key), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaises(ValidationError):
                    load_experiment(path)

    def test_removed_mode_rejected(self):
        for change in ({"architecture": "orchestrated"}, {"orchestration": {}}):
            experiment = json.loads(EXPERIMENT.read_text())
            experiment["runtime"].update(change)
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaises(ValueError):
                    load_experiment(path)

    def test_wire_profile_validation(self):
        for profile in ("unknown", "mistral_nemo", "nemotron_v2"):
            experiment = load_experiment(EXPERIMENT)
            experiment["models"][0]["lmstudio_profile"] = profile
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaises(ValueError):
                    load_experiment(path)

        for name, profile in (
                ("mistral-nemo-instruct-2407", "mistral_nemo"),
                ("nemotron-nano-12b-v2", "nemotron_v2")):
            experiment = load_experiment(ROOT / f"config/experiment-building-{name}.json")
            model = experiment["models"][0]
            config = runtime_config(experiment, model["id"])
            self.assertEqual(config["lmstudio_profile"], profile)
            experiment["runtime"]["backend"] = "ollama"
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaisesRegex(ValueError, "backend/model"):
                    load_experiment(path)

    def test_missing_variant_policy_requires_complete_metadata_pins(self):
        original = load_experiment(ROOT/"config/experiment-building-nemotron-nano-12b-v2.json")
        for field, value in (("allow_missing_variant", "true"), ("model_variant", "guessed"),
                             ("quantization", None), ("quantization", ""),
                             ("model_size_bytes", 0), ("model_size_bytes", True)):
            experiment = copy.deepcopy(original)
            experiment["models"][0][field] = value
            with self.subTest(field=field, value=value), tempfile.TemporaryDirectory() as directory:
                path = Path(directory)/"experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaises(ValueError):
                    load_experiment(path)

    def test_invalid_shared_budgets_are_rejected_before_services(self):
        original = load_experiment(EXPERIMENT)
        for key, value in (("max_model_turns", 0), ("max_tool_calls", True),
                           ("validation_retries", -1), ("step_seconds", 0),
                           ("history_steps", -1), ("scenario_start", -1),
                           ("warmup_seconds", -1), ("task_timeout_seconds", float("inf")),
                           ("request_timeout_seconds", 0), ("sandbox_timeout_seconds", True)):
            experiment = copy.deepcopy(original)
            experiment["runtime"][key] = value
            with self.subTest(key=key, value=value), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaises(ValueError):
                    load_experiment(path)
        for key, value in (("num_ctx", 0), ("num_predict", -1),
                           ("temperature", float("nan")), ("temperature", True)):
            experiment = copy.deepcopy(original)
            experiment["runtime"]["generation"][key] = value
            with self.subTest(key=key, value=value), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaises(ValueError):
                    load_experiment(path)

    def test_shared_runtime_and_explicit_model_are_resolved_without_inheritance(self):
        experiment = load_experiment(EXPERIMENT)
        runtime = load_config(EXPERIMENT)
        config = load_config(EXPERIMENT, "gemma4-12b-lmstudio")
        self.assertNotIn("model", runtime)
        self.assertEqual(config["backend"], "lmstudio")
        self.assertEqual(config["model"], "google/gemma-4-12b")
        self.assertEqual(config["generation"], runtime["generation"])
        self.assertNotIn("extends", config)
        config["generation"]["seed"] = -1
        self.assertEqual(experiment["runtime"]["generation"]["seed"], 42)

    def test_unknown_or_duplicate_selections_are_rejected(self):
        for selection in ([], ["unknown"], ["a", "a"], True, 1):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                choose(selection, ["a", "b"], "items")
        self.assertEqual(choose("all", ["a", "b"], "items"), ["a", "b"])
        with self.assertRaises(ValueError):
            runtime_config(load_experiment(EXPERIMENT), "unknown")

    def test_duplicate_models_invalid_backend_and_budget_overrides_are_rejected(self):
        original = load_experiment(EXPERIMENT)
        for kind in ("duplicate", "backend", "budget"):
            experiment = copy.deepcopy(original)
            if kind == "duplicate":
                experiment["models"].append(copy.deepcopy(experiment["models"][0]))
            elif kind == "backend":
                experiment["runtime"]["backend"] = "unknown"
            else:
                experiment["models"][0]["generation"] = {"num_predict": 100}
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.subTest(kind=kind), self.assertRaises(ValueError):
                    load_experiment(path)

    def test_catalogue_paths_are_explicit_and_exist(self):
        experiment = load_experiment(EXPERIMENT)
        for name in ("tasks", "scenarios"):
            self.assertTrue(catalogue_path(experiment, name).is_file())

    def test_result_name_contains_experiment_and_utc_timestamp(self):
        experiment = load_experiment(EXPERIMENT)
        local_time = datetime(2026, 11, 28, 14, 30, tzinfo=timezone(timedelta(hours=1)))
        self.assertEqual(result_name(experiment, local_time),
                         "building-gemma4-12b__20261128T133000000000Z")

    def test_experiment_name_cannot_escape_results_directory(self):
        experiment = load_experiment(EXPERIMENT)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiment.json"
            for name in ("../escape", "", "/absolute"):
                experiment["name"] = name
                path.write_text(json.dumps(experiment))
                with self.subTest(name=name), self.assertRaises(ValueError):
                    load_experiment(path)

    def test_invalid_seeds_and_selection_flags_are_rejected_before_planning_or_running(self):
        original = load_experiment(EXPERIMENT)
        for section, key, value in (
                ("selection", "allow_reasoning_differences", "false"),
                ("selection", "repetitions", 0)):
            experiment = copy.deepcopy(original)
            experiment[section][key] = value
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    load_experiment(path)

        for seed in (True, 1.5):
            experiment = copy.deepcopy(original)
            experiment["runtime"]["generation"]["seed"] = seed
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaises(ValueError):
                    load_experiment(path)
