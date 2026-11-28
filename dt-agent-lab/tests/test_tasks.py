import unittest

from lab.battery import BUILDING_IDS, make_building_task
from lab.tasks import evaluate, same_value


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.before = {"reaTZon_y": 293.15, "weaSta_reaWeaTDryBul_y": 274.15,
                       "reaPHeaPum_y": 2000, "reaCO2RooAir_y": 450}
        self.history = {"time": [0, 30, 60], "reaTZon_y": [292.15, 293.15, 294.15]}

    def test_every_task_has_reference_solution(self):
        for task_id in BUILDING_IDS:
            task = make_building_task(task_id, self.before, self.history)
            actions = [{"value": value, "action": "setTemperatureSetpoint", "status": "applied"}
                       for value in task.action_values]
            after = {"oveTSet_u": task.action_values[-1] + 273.15 if task.action_values else 293.15,
                     "oveTSet_activate": 1 if task.action_values else 0}
            checks = evaluate(task, {"answers": task.expected}, actions, after)
            self.assertTrue(checks["answer_correct"], task_id)
            self.assertTrue(checks["actions_correct"], task_id)
            self.assertTrue(checks["effect_correct"], task_id)

    def test_duplicate_actions_fail(self):
        task = make_building_task("building.direct_action", self.before, self.history)
        action = {"value": 22, "action": "setTemperatureSetpoint", "status": "applied"}
        checks = evaluate(task, {"answers": task.expected}, [action, action],
                          {"oveTSet_u": 295.15, "oveTSet_activate": 1})
        self.assertFalse(checks["actions_correct"])

    def test_booleans_are_not_numbers(self):
        self.assertFalse(same_value(1, True, 0.01))
        self.assertFalse(same_value(True, 1, 0.01))
        self.assertFalse(same_value(float("nan"), 1, 0.01))

    def test_expected_mean(self):
        task = make_building_task("building.aggregation", self.before, self.history)
        self.assertAlmostEqual(task.expected["mean_c"], 20)


if __name__ == "__main__":
    unittest.main()
