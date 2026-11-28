"""Offline plan checks: never contact models, Docker or physical services."""
import copy
import unittest

from lab.benchmark import build_plan
from lab.configuration import ROOT, load_experiment
from lab.battery import BUILDING_IDS


class BenchmarkPlanTests(unittest.TestCase):
    def setUp(self):
        self.experiment = load_experiment(ROOT / "config/experiment-building-qwen35-9b.json")
        # In-memory multi-model fixture; no obsolete experiment file required.
        self.experiment["models"] = [
            experiment["models"][0]
            for path in sorted((ROOT / "config").glob("experiment-building-*.json"))
            if (experiment := load_experiment(path))["runtime"]["architecture"] == "direct"]

    def plan(self, **kwargs):
        return build_plan(self.experiment, models=["qwen35-9b-lmstudio"], **kwargs)

    def test_active_experiment_contains_only_inline_lmstudio_models(self):
        self.assertEqual(self.experiment["runtime"]["backend"], "lmstudio")
        self.assertEqual(len(self.experiment["models"]), 6)
        for model in self.experiment["models"]:
            self.assertNotIn("config", model)
            self.assertNotIn("extends", model)

    def test_complete_reproducible_plan_has_all_cases_and_forms(self):
        plan = self.plan(repetitions=2, request_forms=["direct", "conversational"])
        self.assertEqual(plan, self.plan(repetitions=2, request_forms=["direct", "conversational"]))
        self.assertEqual(plan["execution_count"], 160)
        cells = {(row["task_id"], row["variant"], row["request_form"], row["repetition"])
                 for row in plan["schedule"]}
        self.assertEqual(len(cells), 160)
        for row in plan["schedule"]:
            self.assertEqual(row["generation_seed"], 42 + row["repetition"])

    def test_common_reasoning_cohort_has_same_shared_budgets(self):
        plan = build_plan(self.experiment, models=["qwen35-9b-lmstudio", "nemotron3-nano-4b-lmstudio"],
                          repetitions=1)
        self.assertEqual(plan["execution_count"], 80)
        self.assertEqual(set(plan["reasoning_policies"].values()), {"off"})
        configs = list(plan["models"].values())
        self.assertEqual(configs[0]["generation"], configs[1]["generation"])

    def test_reasoning_differences_require_explicit_opt_in(self):
        with self.assertRaisesRegex(ValueError, "Reasoning"):
            build_plan(self.experiment)
        plan = build_plan(self.experiment, allow_reasoning_differences=True, repetitions=1)
        self.assertEqual(plan["execution_count"], 240)

    def test_reduced_pilot_is_just_a_selection_of_the_same_experiment(self):
        plan = self.plan(tasks=["building.observation", "building.clarification"],
                         variants=["tools"], request_forms=["direct"], repetitions=1)
        self.assertEqual(plan["execution_count"], 2)
        self.assertEqual(plan["selection"]["scenarios"], ["configured"])
        self.assertEqual(plan["experiment"], self.experiment)

    def test_single_model_experiment_is_independent_and_plans_forty_trials(self):
        experiment = load_experiment(ROOT / "config/experiment-building-nemotron3-nano-4b.json")
        plan = build_plan(experiment)
        self.assertEqual(plan["experiment_name"], "building-nemotron3-nano-4b")
        self.assertEqual(plan["execution_count"], 40)
        self.assertEqual({row["variant"] for row in plan["schedule"]},
                         {"code", "tools", "claims", "validated"})
        self.assertEqual(plan["selection"]["repetitions"], 1)
        self.assertEqual(plan["selection"]["models"], ["nemotron3-nano-4b-lmstudio"])

    def test_llama_experiment_covers_ten_tasks_in_every_variant(self):
        experiment = load_experiment(ROOT / "config/experiment-building-llama32-3b.json")
        plan = build_plan(experiment)
        self.assertEqual(plan["execution_count"], 40)
        expected_tasks = set(BUILDING_IDS)
        expected_variants = {"code", "tools", "claims", "validated"}
        self.assertEqual({(row["task_id"], row["variant"]) for row in plan["schedule"]},
                         {(task, variant) for task in expected_tasks for variant in expected_variants})
        self.assertEqual(plan["selection"]["scenarios"], ["configured"])
        self.assertEqual(plan["selection"]["request_forms"], ["direct"])
        self.assertEqual(plan["selection"]["repetitions"], 1)
        self.assertEqual(plan["selection"]["models"], ["llama32-3b-lmstudio"])
        self.assertEqual(experiment["models"][0]["model"], "llama3.2-3b")
        self.assertEqual(plan["models"]["llama32-3b-lmstudio"]["generation"]["num_ctx"], 8192)

    def test_physical_scenario_axis_and_resolved_settings_are_explicit(self):
        plan = self.plan(repetitions=1, scenarios=["configured", "winter_evening"])
        self.assertEqual(plan["execution_count"], 80)
        self.assertEqual({row["scenario"] for row in plan["schedule"]},
                         {"configured", "winter_evening"})
        configs = plan["scenario_configs"]["qwen35-9b-lmstudio"]
        self.assertEqual(configs["configured"]["scenario_start"], 604800)
        self.assertEqual(configs["winter_evening"]["scenario_start"], 666000)

    def test_invalid_repetitions_or_selection_fail(self):
        for repetitions in (0, -1, True, 1.5):
            with self.subTest(repetitions=repetitions), self.assertRaises(ValueError):
                self.plan(repetitions=repetitions)
        for field in ("tasks", "variants", "request_forms", "scenarios"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.plan(**{field: ["unknown"]})
        with self.assertRaises(ValueError):
            build_plan(self.experiment, models=[])

    def test_input_is_not_mutated(self):
        original = copy.deepcopy(self.experiment)
        self.plan(repetitions=1)
        self.assertEqual(original, self.experiment)
