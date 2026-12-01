"""The only tests tied to the current four-model campaign configuration."""
import unittest

from lab.benchmark import build_plan
from lab.configuration import ROOT, load_experiment
from lab.scenarios import load_scenarios


class CampaignTests(unittest.TestCase):
    def test_four_independent_direct_experiments_share_the_frozen_protocol(self):
        paths = sorted((ROOT/"config").glob("experiment-*.json"))
        self.assertEqual(len(paths), 4)
        experiments = [load_experiment(path) for path in paths]
        baseline = experiments[0]
        registry = load_scenarios()
        self.assertEqual(set(registry["profiles"]), {"configured", "hot_afternoon"})
        expected_selection = {
            "models": "all", "tasks": "all", "conditions": "all",
            "scenarios": ["configured"], "request_forms": ["direct"],
            "variants": ["code", "tools", "claims", "validated"], "repetitions": 2,
        }
        keys, total = set(), 0
        for path, experiment in zip(paths, experiments):
            with self.subTest(config=path.name):
                self.assertEqual(experiment["protocol"], "3.0")
                self.assertEqual(experiment["runtime"]["architecture"], "direct")
                self.assertEqual(experiment["runtime"], baseline["runtime"])
                self.assertEqual(experiment["selection"], expected_selection)
                self.assertEqual(experiment["catalogues"], {
                    "tasks": "config/tasks_all.json", "scenarios": "config/scenarios.json"})
                self.assertEqual(len(experiment["models"]), 1)
                model = experiment["models"][0]
                self.assertEqual(model["reasoning_effort"], "none")
                keys.add(model["model"])
                plan = build_plan(experiment)
                self.assertEqual(plan["execution_count"], 192)
                self.assertEqual(len(plan["selection"]["tasks"]), 10)
                self.assertEqual(sum(map(len, plan["selection"]["conditions"].values())), 24)
                self.assertEqual({row["generation_seed"] for row in plan["schedule"]}, {42, 43})
                total += plan["execution_count"]
        self.assertEqual(total, 768)
        self.assertEqual(keys, {"google/gemma-4-12b-qat", "qwen/qwen3-14b",
                               "ministral-3-14b-instruct-2512", "nvidia_nvidia-nemotron-nano-12b-v2"})
