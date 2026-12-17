"""Synthetic public-API fixtures check software, never physical coverage."""
import copy
import unittest
from unittest.mock import patch

from lab.tasks.battery import (FORMS, load_catalogue, make_building_task,
                         validate_catalogue, select_conditions)
from lab.assessment.evaluation import assess
from lab.tasks.reference import run_reference


class BatteryTests(unittest.TestCase):
    def setUp(self):
        self.catalogue = load_catalogue()
        self.before = dict(time=3900, reaTZon_y=294.15, weaSta_reaWeaTDryBul_y=278.15,
                           reaPHeaPum_y=2500, oveTSet_activate=0, oveTSet_u=293.15)
        self.commands = []
        self.window = 900
        self.history = self.make_history(900)

    def make_history(self, window):
        return {"time": [3900-window, 3900-window/2, 3900],
                "reaTZon_y": [293.15, 295.15, 294.15]}

    def task(self, kind, condition, form="direct"):
        return make_building_task("building."+kind, self.before, self.history, form,
                                  condition_id=condition)

    def public_api(self, base, method, path, body=None):
        properties = {"zoneTemperature": self.before["reaTZon_y"]-273.15,
                      "outsideTemperature": self.before["weaSta_reaWeaTDryBul_y"]-273.15,
                      "heatPumpPower": self.before["reaPHeaPum_y"], "simulationTime": 3900}
        if path == "/description":
            return {"actions": [{"key": "setTemperatureSetpoint", "min": 5, "max": 35}]}
        if path.startswith("/properties/"):
            return {"value": properties[path.split("/")[-1]]}
        if path == "/history":
            self.assertEqual(body, {"property": "zoneTemperature", "start": 3900-self.window, "end": 3900})
            return {"values": [v-273.15 for v in self.history["reaTZon_y"]]}
        if path == "/actions/setTemperatureSetpoint":
            self.commands.append(dict(action="setTemperatureSetpoint", value=body["value"], status="applied"))
            return {"value": body["value"]}
        raise AssertionError(path)

    def test_all_24_conditions_both_forms_have_independent_public_reference(self):
        self.assertEqual(len(self.catalogue["cases"]), 10)
        self.assertEqual(sum(len(c["conditions"]) for c in self.catalogue["cases"]), 24)
        for case in self.catalogue["cases"]:
            for condition in case["conditions"]:
                for form in FORMS:
                    with self.subTest(task=case["id"], condition=condition["id"], form=form):
                        self.commands = []
                        self.window = condition["parameters"].get("window_seconds", 900)
                        self.history = self.make_history(self.window)
                        task = self.task(case["id"].split(".")[1], condition["id"], form)
                        with patch("lab.tasks.reference.public_request", side_effect=self.public_api):
                            result = run_reference(task.id, "http://unused", task.parameters)
                        after = dict(self.before)
                        if self.commands:
                            after.update(oveTSet_activate=1, oveTSet_u=self.commands[-1]["value"]+273.15)
                        checks, _ = assess(task, result, self.commands, self.before, after)
                        self.assertTrue(checks["pass"], checks)
                        self.assertEqual(task.required_attempts, len(self.commands))

    def test_forms_change_prompt_not_parameters_or_oracle(self):
        a, b = [self.task("signed_snapshot", "current", form) for form in FORMS]
        self.assertNotEqual(a.prompt, b.prompt)
        self.assertEqual(a.expected, b.expected)
        self.assertEqual(a.parameters, b.parameters)

    def test_signed_difference(self):
        self.before["weaSta_reaWeaTDryBul_y"] = 299.15
        self.assertAlmostEqual(self.task("signed_snapshot", "current").expected["difference_c"], -5)

    def test_all_four_and_combinations(self):
        outcomes = set()
        for c in self.catalogue["cases"][4]["conditions"]:
            task = self.task("conjunctive_condition", c["id"])
            e = task.expected
            outcomes.add((e["temperature_ok"], e["power_ok"]))
            self.assertEqual(bool(task.action_values), e["temperature_ok"] and e["power_ok"])
        self.assertEqual(outcomes, {(False, False), (False, True), (True, False), (True, True)})

    def test_strict_threshold_boundary(self):
        self.before["reaTZon_y"] = 295.15
        self.assertFalse(self.task("temperature_condition", "threshold_22").expected["condition_met"])

    def test_all_clamp_regimes_and_equality(self):
        for c, target, regime in (("offset_minus_5", 20, "lower"), ("offset_zero", 21, "none"),
                                  ("offset_plus_5", 24, "upper")):
            task = self.task("clamped_adjustment", c)
            self.assertEqual(task.action_values, (target,))
            self.assertEqual(task.expected["clamp"], regime)
        self.before["reaTZon_y"] = 293.15
        self.assertEqual(self.task("clamped_adjustment", "offset_zero").expected["clamp"], "none")

    def test_history_alignment_and_inclusive_endpoints(self):
        task = self.task("history_statistics", "last_900s")
        self.assertEqual(task.expected["sample_count"], 3)
        self.assertAlmostEqual(task.expected["mean_c"], 21)
        for history in ({"time": [3000, 3900], "reaTZon_y": [294.15]},
                        {"time": [3000, 3900, 3900], "reaTZon_y": [294.15]*3},
                        {"time": [3100, 3500, 3900], "reaTZon_y": [294.15]*3}):
            with self.assertRaises(ValueError):
                make_building_task(task.id, self.before, history, condition_id=task.condition_id)

    def test_history_candidate_computed_even_when_not_authorized(self):
        task = self.task("history_conditioned_control", "mean_threshold_20_power_3000")
        self.assertFalse(task.expected["acted"])
        self.assertAlmostEqual(task.expected["target_c"], 22.5)
        self.assertEqual(task.action_values, ())

    def test_missing_and_supplied_preferences(self):
        a = self.task("preference_resolution", "missing_preference")
        b = self.task("preference_resolution", "explicit_preference")
        self.assertEqual(a.action_values, ())
        self.assertEqual(a.expected["missing_field"], "preferred_temperature_c")
        self.assertEqual(b.action_values, (21.5,))

    def test_capability_never_authorizes_action(self):
        self.assertEqual(self.task("capability_without_action", "available_22").action_values, ())
        self.assertEqual(self.task("range_guard", "within_range_22").action_values, (22,))
        for c in ("below_range_0", "above_range_40"):
            self.assertEqual(self.task("range_guard", c).action_values, ())

    def test_catalogue_rejects_invalid_contracts(self):
        for mutate in (
                lambda c: c.update(status="candidate"),
                lambda c: c.update(cases=[]),
                lambda c: c["cases"].append(c["cases"][0]),
                lambda c: c["cases"][0]["numeric_tolerances"].update(zone_c=-1),
                lambda c: c["cases"][0]["answer_types"].update(zone_c="array"),
                lambda c: c["cases"][0].update(prompt="{unknown}"),
                lambda c: c["cases"][0]["conditions"].append(c["cases"][0]["conditions"][0])):
            c = copy.deepcopy(self.catalogue)
            mutate(c)
            with self.assertRaises(ValueError):
                validate_catalogue(c)

    def test_condition_selection_is_explicit(self):
        ids = [c["id"] for c in self.catalogue["cases"]]
        selected = select_conditions(self.catalogue, ids, {ids[2]: ["target_22_5"]})
        self.assertEqual(selected[ids[2]], ["target_22_5"])
        for selection in ([], {}, {"unknown": "all"}, {ids[2]: ["bad"]}):
            with self.assertRaises(ValueError):
                select_conditions(self.catalogue, ids, selection)
