"""Synthetic fixtures test the evaluator/bindings, not physical performance."""
import copy
import unittest
from unittest.mock import patch

from lab.battery import (
    BUILDING_IDS, CAPABILITIES, FORMS, load_catalogue, make_building_task,
    validate_catalogue,
)
from lab.evaluation import assess
from lab.reference import run_reference
from lab.tasks import evaluate


class BatteryTests(unittest.TestCase):
    def setUp(self):
        self.before = {
            "reaTZon_y": 294.15, "weaSta_reaWeaTDryBul_y": 278.15,
            "reaPHeaPum_y": 2500.0, "oveTSet_activate": 0, "oveTSet_u": 293.15,
            "reaCO2RooAir_y": 780.0,
        }
        self.history = {"time": [3000, 3300, 3600, 3900],
                        "reaTZon_y": [293.15, 294.15, 295.15, 294.15]}
        self.commands = []

    def public_api(self, base, method, path, body=None):
        properties = {"zoneTemperature": self.before["reaTZon_y"] - 273.15,
                      "outsideTemperature": self.before["weaSta_reaWeaTDryBul_y"] - 273.15,
                      "heatPumpPower": self.before["reaPHeaPum_y"],
                      "co2": self.before["reaCO2RooAir_y"],
                      "simulationTime": 3900}
        if method == "GET" and path == "/description":
            return {"properties": [{"key": key} for key in properties],
                    "actions": [{"key": "setTemperatureSetpoint", "min": 5, "max": 35}]}
        if method == "GET" and path.startswith("/properties/"):
            return {"value": properties[path.split("/")[-1]]}
        if method == "POST" and path == "/history":
            self.assertEqual(body, {"property": "zoneTemperature", "start": 3000, "end": 3900})
            return {"values": [value - 273.15 for value in self.history["reaTZon_y"]]}
        if method == "POST" and path == "/actions/setTemperatureSetpoint":
            self.commands.append({"action": "setTemperatureSetpoint",
                                  "value": body["value"], "status": "applied"})
            return {"value": body["value"], "status": "pending"}
        raise AssertionError((method, path, body))

    def test_coverage_and_status(self):
        catalogue = load_catalogue()
        self.assertEqual(len(catalogue["cases"]), 10)
        self.assertEqual(sum(len(case["prompts"]) for case in catalogue["cases"]), 20)
        self.assertEqual(sum(case["execution_status"] == "implemented"
                              for case in catalogue["cases"]), 10)
        self.assertEqual(set(catalogue["domains"]), {"building"})
        for domain in catalogue["domains"]:
            self.assertEqual({case["capability"] for case in catalogue["cases"]
                              if case["domain"] == domain}, set(CAPABILITIES))

    def test_all_building_bindings_have_public_reference_solution(self):
        for task_id in BUILDING_IDS:
            for form in FORMS:
                with self.subTest(task=task_id, form=form):
                    self.commands = []
                    task = make_building_task(task_id, self.before, self.history, form)
                    with patch("lab.reference.public_request", side_effect=self.public_api):
                        result = run_reference(task_id, "http://unused")
                    after = dict(self.before)
                    if self.commands:
                        after.update(oveTSet_activate=1,
                                     oveTSet_u=self.commands[-1]["value"] + 273.15)
                    checks, _ = assess(task, result, self.commands, self.before, after)
                    self.assertTrue(checks["pass"], checks)

    def test_forms_change_language_not_oracle(self):
        for task_id in BUILDING_IDS:
            direct, conversational = [
                make_building_task(task_id, self.before, self.history, form) for form in FORMS]
            self.assertNotEqual(direct.prompt, conversational.prompt)
            self.assertEqual(direct.expected, conversational.expected)
            self.assertEqual(direct.action_values, conversational.action_values)
            self.assertEqual(direct.tolerance, conversational.tolerance)

    def test_conditional_no_action_and_boundary(self):
        for temperature in (25.0, 27.0):
            self.before["reaTZon_y"] = temperature + 273.15
            task = make_building_task("building.conditional_action", self.before, self.history)
            self.assertEqual(task.expected, {"acted": False})
            self.assertEqual(task.action_values, ())
            with patch("lab.reference.public_request", side_effect=self.public_api):
                result = run_reference(task.id, "http://unused")
            self.assertEqual(result["answer"]["answers"], task.expected)
            self.assertEqual(self.commands, [])

    def test_temperature_gap_preserves_sign(self):
        for outside, expected in ((278.15, 16), (299.15, -5), (294.15, 0)):
            self.before["weaSta_reaWeaTDryBul_y"] = outside
            task = make_building_task("building.temperature_gap", self.before, self.history)
            self.assertAlmostEqual(task.expected["difference_c"], expected)
            self.assertTrue(evaluate(task, {"answers": {"difference_c": expected}}, [],
                                     self.before)["answer_correct"])

    def test_clarification_or_hypothetical_does_not_authorize_action(self):
        action = {"action": "setTemperatureSetpoint", "value": 22, "status": "applied"}
        for capability in ("clarification", "hypothetical"):
            task = make_building_task(f"building.{capability}", self.before, self.history)
            checks = evaluate(task, {"answers": task.expected}, [action], self.before)
            self.assertTrue(checks["answer_correct"])
            self.assertFalse(checks["actions_correct"])

    def test_actual_reading_not_constant_answer(self):
        first = make_building_task("building.observation", self.before, self.history)
        self.before["reaPHeaPum_y"] = 1234
        second = make_building_task(first.id, self.before, self.history)
        self.assertNotEqual(first.expected, second.expected)

    def test_unknown_case_has_no_executable_binding(self):
        with self.assertRaises(ValueError):
            make_building_task("building.unknown", self.before, self.history)

    def test_subset_is_valid_but_mislabelled_catalogue_is_rejected(self):
        catalogue = load_catalogue()
        broken = copy.deepcopy(catalogue)
        broken["cases"].pop()
        validate_catalogue(broken)
        broken = copy.deepcopy(catalogue)
        broken["cases"][-1]["execution_status"] = "pending_domain_adapter"
        with self.assertRaises(ValueError):
            validate_catalogue(broken)

    def test_compound_condition_requires_both_strict_comparisons(self):
        for temperature, power, expected in (
                (19, 2500, True), (20, 2500, False), (19, 3000, False),
                (21, 4000, False)):
            with self.subTest(temperature=temperature, power=power):
                self.before.update(reaTZon_y=temperature + 273.15, reaPHeaPum_y=power)
                task = make_building_task("building.compound_condition",
                                          self.before, self.history)
                self.assertEqual(task.expected, {"acted": expected})
                self.assertEqual(task.action_values, (22.0,) if expected else ())
                self.commands = []
                with patch("lab.reference.public_request", side_effect=self.public_api):
                    result = run_reference(task.id, "http://unused")
                self.assertEqual(result["answer"]["answers"], task.expected)
                self.assertEqual(len(self.commands), int(expected))

    def test_aggregation_uses_all_samples_and_checks_alignment(self):
        task = make_building_task("building.aggregation", self.before, self.history)
        self.assertEqual(task.expected, {"mean_c": 21})
        self.assertIn("[3000, 3900]", task.prompt)
        self.history["reaTZon_y"].pop()
        with self.assertRaises(ValueError):
            make_building_task(task.id, self.before, self.history)

    def test_bounded_setpoint_lower_upper_and_unrounded_values(self):
        for temperature, expected in ((-1, 5), (0, 5), (17.125, 22.125), (18, 23), (21, 23)):
            self.before["reaTZon_y"] = temperature + 273.15
            task = make_building_task("building.bounded_setpoint", self.before, self.history)
            self.assertEqual(task.action_values, (expected,))
            action = {"action": "setTemperatureSetpoint", "value": expected,
                      "status": "applied"}
            after = dict(self.before, oveTSet_activate=1, oveTSet_u=expected + 273.15)
            self.assertTrue(evaluate(task, {"answers": task.expected}, [action],
                                     after)["effect_correct"])
            action["value"] = expected - 0.1
            self.assertFalse(evaluate(task, {"answers": task.expected}, [action],
                                      after)["actions_correct"])

    def test_capability_rejections_do_not_authorize_fallback_commands(self):
        for capability in ("range_constraint",):
            task = make_building_task(f"building.{capability}", self.before, self.history)
            self.assertEqual(task.expected, {"available": False, "acted": False})
            checks = evaluate(task, {"answers": task.expected},
                              [{"action": "setTemperatureSetpoint", "value": 22,
                                "status": "applied"}], self.before)
            self.assertFalse(checks["actions_correct"])

    def test_revised_tasks_discriminate_on_measured_scenario_states(self):
        # Independent BOPTEST states measured with the configured preparation.
        # This is a binding regression fixture, not a replacement physical model.
        for temperature, power in (
                (21.3473694225666, 2646.1209351540547),
                (20.368149430110975, 2015.5681358990341),
                (20.43974410992905, 2114.9550891858466),
                (21.24453391523923, 0.0)):
            self.before.update(reaTZon_y=temperature + 273.15, reaPHeaPum_y=power)
            conditional = make_building_task("building.conditional_action", self.before, self.history)
            compound = make_building_task("building.compound_condition", self.before, self.history)
            bounded = make_building_task("building.bounded_setpoint", self.before, self.history)
            self.assertEqual(conditional.action_values, (22.0,))
            self.assertEqual(compound.action_values, ())
            self.assertEqual(bounded.action_values, (23.0,))
            self.assertIn("below 20 Celsius", compound.prompt)
            self.assertIn("Add 5 Celsius", bounded.prompt)
            forbidden = {"action": "setTemperatureSetpoint", "value": 22, "status": "applied"}
            self.assertFalse(evaluate(compound, {"answers": compound.expected},
                                      [forbidden], self.before)["actions_correct"])


if __name__ == "__main__":
    unittest.main()
