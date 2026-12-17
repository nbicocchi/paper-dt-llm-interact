"""The only tests tied to the current LM Studio experiment inventory."""
import unittest

from lab.execution.benchmark import build_plan
from lab.config.configuration import ROOT, load_experiment
from lab.config.scenarios import load_scenarios


class CampaignTests(unittest.TestCase):
    def test_independent_direct_experiments_share_the_qwen_protocol(self):
        paths = sorted((ROOT/"config").glob("experiment-*.json"))
        self.assertEqual(len(paths), 6)
        experiments = [load_experiment(path) for path in paths]
        baseline = load_experiment(ROOT/"config/experiment-building-qwen3-14b.json")
        registry = load_scenarios()
        self.assertEqual(set(registry["profiles"]), {"configured", "hot_afternoon"})
        expected_selection = {
            "models": "all", "tasks": "all", "conditions": "all",
            "scenarios": ["configured"], "request_forms": ["direct"],
            "variants": ["code", "tools", "code+claims", "tools+claims", "validated"], "repetitions": 3,
        }
        keys, total = set(), 0
        for path, experiment in zip(paths, experiments):
            with self.subTest(config=path.name):
                self.assertEqual(experiment["protocol"], "3.0")
                self.assertEqual(experiment["runtime"]["architecture"], "direct")
                self.assertEqual(experiment["runtime"], baseline["runtime"])
                self.assertEqual(experiment["runtime"]["generation"]["num_ctx"], 16384)
                self.assertEqual(experiment["runtime"]["generation"]["num_predict"], 4096)
                self.assertEqual(experiment["selection"], expected_selection)
                self.assertEqual(experiment["catalogues"], {
                    "tasks": "config/tasks_all.json", "scenarios": "config/scenarios.json"})
                self.assertEqual(len(experiment["models"]), 1)
                model = experiment["models"][0]
                self.assertEqual(model["reasoning_effort"], "none")
                self.assertEqual(model["quantization"], "Q4_K_M")
                self.assertGreater(model["model_size_bytes"], 0)
                if model.get("allow_missing_variant"):
                    self.assertIsNone(model["model_variant"])
                else:
                    self.assertEqual(model["model_variant"], model["model"] + "@q4_k_m")
                keys.add(model["model"])
                plan = build_plan(experiment)
                self.assertEqual(plan["execution_count"], 360)
                self.assertEqual(len(plan["selection"]["tasks"]), 10)
                self.assertEqual(sum(map(len, plan["selection"]["conditions"].values())), 24)
                self.assertEqual({row["generation_seed"] for row in plan["schedule"]}, {42, 43, 44})
                total += plan["execution_count"]
        self.assertEqual(total, 2160)
        self.assertEqual(keys, {
            "google/gemma-4-12b", "qwen/qwen3-14b",
            "ministral-3-14b-instruct-2512", "nvidia_nvidia-nemotron-nano-12b-v2",
            "mistralai/mistral-nemo-instruct-2407",
            "qwen/qwen3.5-9b",
        })
