"""Generic offline planner behavior; actual campaign settings live in test_campaign."""
import copy
from itertools import product
import unittest

from lab.execution.benchmark import build_plan
from lab.config.configuration import ROOT, load_experiment


class BenchmarkPlanTests(unittest.TestCase):
    def setUp(self):
        self.experiment = load_experiment(ROOT/"config/experiment-building-gemma4-12b.json")
        # Normalize this fixture: counts below do not describe the current campaign.
        self.experiment["selection"]["scenarios"] = ["configured"]
        self.experiment["selection"]["repetitions"] = 1

    def plan(self, **kwargs):
        return build_plan(self.experiment, **kwargs)

    def test_cartesian_schedule_is_unique_reproducible_and_does_not_mutate_input(self):
        original = copy.deepcopy(self.experiment)
        options = dict(repetitions=2, request_forms=["direct", "conversational"],
                       scenarios=["configured", "hot_afternoon"])
        plan = self.plan(**options)
        self.assertEqual(plan, self.plan(**options))
        self.assertEqual(original, self.experiment)
        selection = plan["selection"]
        keys = ("task_id", "condition_id", "variant", "request_form", "scenario", "repetition")
        actual = [tuple(row[key] for key in keys) for row in plan["schedule"]]
        expected = [(task, condition, variant, form, scenario, repetition)
                    for task in selection["tasks"] for condition in selection["conditions"][task]
                    for variant, form, scenario, repetition in product(
                        selection["variants"], selection["request_forms"], selection["scenarios"], range(2))]
        self.assertCountEqual(actual, expected)
        self.assertEqual(plan["execution_count"], len(expected))
        self.assertEqual(len({row["execution_id"] for row in plan["schedule"]}), len(expected))
        for row in plan["schedule"]:
            self.assertEqual(row["generation_seed"],
                             self.experiment["runtime"]["generation"]["seed"]+row["repetition"])

    def add_fixture_model(self, effort):
        model = dict(self.experiment["models"][0], id="fixture", model="fixture", reasoning_effort=effort)
        self.experiment["models"].append(model)

    def test_reasoning_differences_require_opt_in_but_common_policy_does_not(self):
        self.add_fixture_model("none")
        plan = self.plan()
        self.assertEqual(set(plan["reasoning_policies"].values()), {"off"})
        a, b = plan["models"].values()
        self.assertEqual(a["generation"], b["generation"])

        self.experiment["models"][-1]["reasoning_effort"] = "high"
        with self.assertRaisesRegex(ValueError, "Reasoning"):
            self.plan()
        self.assertEqual(set(self.plan(allow_reasoning_differences=True)[
            "reasoning_policies"].values()), {"off", "on"})

    def test_reduced_pilot_is_a_selection_of_the_same_experiment(self):
        plan = self.plan(tasks=["building.signed_snapshot", "building.preference_resolution"],
                         conditions={"building.preference_resolution": ["missing_preference"]},
                         variants=["tools"])
        self.assertEqual(plan["execution_count"], 2)
        self.assertEqual(plan["experiment"], self.experiment)

    def test_physical_scenarios_do_not_change_condition_parameters(self):
        plan = self.plan(scenarios=["configured", "hot_afternoon"])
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

    def test_history_capacity_is_checked_on_selected_conditions(self):
        self.experiment["runtime"]["history_steps"] = 3
        with self.assertRaisesRegex(ValueError, "requires 3600s"):
            self.plan(scenarios=["configured", "hot_afternoon"])
        plan = self.plan(tasks=["building.history_statistics"],
                         conditions={"building.history_statistics": ["last_900s"]})
        self.assertEqual(plan["execution_count"], len(self.experiment["selection"]["variants"]))

    def test_task_subset_keeps_valid_condition_settings_for_other_families(self):
        self.experiment["selection"]["conditions"] = {
            "building.history_statistics": ["last_900s"]}
        plan = self.plan(tasks=["building.signed_snapshot"])
        self.assertEqual(plan["execution_count"], len(self.experiment["selection"]["variants"]))
        self.experiment["selection"]["conditions"]["building.history_statistics"] = ["typo"]
        with self.assertRaisesRegex(ValueError, "conditions"):
            self.plan(tasks=["building.signed_snapshot"])
