"""Offline previews. Extra model identities below are fixtures, not configured models."""
import copy
import unittest

from lab.benchmark import build_plan
from lab.configuration import ROOT, load_experiment


class BenchmarkPlanTests(unittest.TestCase):
    def setUp(self):
        self.experiment = load_experiment(ROOT/"config/experiment-building-gemma4-12b.json")
        # Most tests isolate the task/condition axis on one physical scenario.
        self.experiment["selection"]["scenarios"] = ["configured"]

    def plan(self, **kwargs):
        return build_plan(self.experiment, **kwargs)

    def test_complete_reproducible_plan_has_all_conditions_and_forms(self):
        a = self.plan(repetitions=2, request_forms=["direct", "conversational"])
        self.assertEqual(a, self.plan(repetitions=2, request_forms=["direct", "conversational"]))
        self.assertEqual(a["execution_count"], 384)
        cells = {tuple(row[k] for k in ("task_id", "condition_id", "variant", "request_form", "repetition"))
                 for row in a["schedule"]}
        self.assertEqual(len(cells), 384)
        for row in a["schedule"]:
            self.assertEqual(row["generation_seed"], 42+row["repetition"])

    def add_fixture_model(self, effort):
        model = dict(self.experiment["models"][0], id="fixture", model="fixture", reasoning_effort=effort)
        self.experiment["models"].append(model)

    def test_common_reasoning_cohort_has_same_shared_budgets(self):
        self.add_fixture_model("none")
        plan = self.plan()
        self.assertEqual(plan["execution_count"], 192)
        self.assertEqual(set(plan["reasoning_policies"].values()), {"off"})
        a, b = plan["models"].values()
        self.assertEqual(a["generation"], b["generation"])

    def test_reasoning_differences_require_explicit_opt_in(self):
        self.add_fixture_model("high")
        with self.assertRaisesRegex(ValueError, "Reasoning"):
            self.plan()
        self.assertEqual(self.plan(allow_reasoning_differences=True)["execution_count"], 192)

    def test_reduced_pilot_is_a_selection_of_the_same_experiment(self):
        plan = self.plan(tasks=["building.signed_snapshot", "building.preference_resolution"],
                         conditions={"building.preference_resolution": ["missing_preference"]},
                         variants=["tools"])
        self.assertEqual(plan["execution_count"], 2)
        self.assertEqual(plan["experiment"], self.experiment)

    def test_current_single_model_config_is_complete(self):
        plan = self.plan()
        self.assertEqual(plan["execution_count"], 96)
        self.assertEqual(plan["selection"]["models"], ["gemma4-12b-lmstudio"])
        self.assertEqual(len(plan["selection"]["tasks"]), 10)
        self.assertEqual(set(plan["selection"]["variants"]), {"code", "tools", "claims", "validated"})

    def test_physical_scenarios_do_not_change_condition_parameters(self):
        plan = self.plan(scenarios=["configured", "hot_afternoon"])
        self.assertEqual(plan["execution_count"], 192)
        configs = plan["scenario_configs"]["gemma4-12b-lmstudio"]
        self.assertEqual(configs["configured"]["scenario_start"], 604800)
        self.assertEqual(configs["hot_afternoon"]["scenario_start"], 19153800)
        pairs = [{(row["task_id"], row["condition_id"]) for row in plan["schedule"]
                  if row["scenario"] == scenario} for scenario in ("configured", "hot_afternoon")]
        self.assertEqual(*pairs)

    def test_invalid_repetitions_or_selection_fail(self):
        for repetitions in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                self.plan(repetitions=repetitions)
        for key in ("tasks", "variants", "request_forms", "scenarios", "models"):
            with self.assertRaises(ValueError):
                self.plan(**{key: ["unknown"]})

    def test_input_is_not_mutated(self):
        original = copy.deepcopy(self.experiment)
        self.plan()
        self.assertEqual(original, self.experiment)

    def test_history_capacity_is_checked_on_selected_conditions(self):
        self.experiment["runtime"]["history_steps"] = 3
        with self.assertRaisesRegex(ValueError, "requires 3600s"):
            self.plan(scenarios=["configured", "hot_afternoon"])
        plan = self.plan(tasks=["building.history_statistics"],
                         conditions={"building.history_statistics": ["last_900s"]})
        self.assertEqual(plan["execution_count"], 4)

    def test_full_two_scenario_schedule_contains_192_distinct_cells(self):
        experiment = load_experiment(ROOT/"config/experiment-building-gemma4-12b.json")
        plan = build_plan(experiment)
        keys = ("scenario", "task_id", "condition_id", "variant", "repetition")
        self.assertEqual(len({tuple(row[k] for k in keys) for row in plan["schedule"]}), 192)
        self.assertEqual(len({row["execution_id"] for row in plan["schedule"]}), 192)

    def test_task_subset_keeps_valid_condition_settings_for_other_families(self):
        self.experiment["selection"]["conditions"] = {
            "building.history_statistics": ["last_900s"]}
        plan = self.plan(tasks=["building.signed_snapshot"])
        self.assertEqual(plan["execution_count"], 4)
        self.experiment["selection"]["conditions"]["building.history_statistics"] = ["typo"]
        with self.assertRaisesRegex(ValueError, "conditions"):
            self.plan(tasks=["building.signed_snapshot"])
