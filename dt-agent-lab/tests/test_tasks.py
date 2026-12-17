"""Per-field scalar checks and attempted/accepted actuation are independent."""
import unittest
from lab.tasks.model import Task, evaluate, same_value
from lab.assessment.evaluation import assess


class TaskTests(unittest.TestCase):
    def test_booleans_are_not_numbers(self):
        self.assertFalse(same_value(1, True, 0.01))
        self.assertFalse(same_value(True, 1, 0.01))
        self.assertFalse(same_value(float("nan"), 1, 0.01))

    def test_per_field_tolerances_and_integer_type(self):
        task = Task("fixture", "", {"n": 3, "t": 21.0, "power": 2500},
                    answer_types={"n": "integer", "t": "number", "power": "number"},
                    numeric_tolerances={"n": 0, "t": .0001, "power": 1})
        for n, t, power, expected in ((3, 21.00005, 2500.9, True),
                                      (3.0, 21, 2500, False), (3, 21.001, 2500, False),
                                      (3, 21, 2502, False), (True, 21, 2500, False)):
            self.assertEqual(evaluate(task, {"answers": dict(n=n, t=t, power=power)}, [], {})[
                "answer_correct"], expected)

    def test_duplicate_accepted_actions_fail(self):
        task = Task("fixture", "", {"acted": True}, (22,))
        action = dict(action="setTemperatureSetpoint", value=22, status="applied")
        self.assertFalse(evaluate(task, {"answers": task.expected}, [action, action], {})["actions_correct"])

    def test_rejected_attempts_fail_no_action_even_without_accepted_commands(self):
        task = Task("fixture", "", {"acted": False}, required_attempts=0)
        before = dict(oveTSet_activate=0, oveTSet_u=293.15)
        for tool, inp, out in (
                ("set_temperature_setpoint", {"value": 40}, {"error": "out of range"}),
                ("execute_python", {}, {"http_calls": [{"request": {"method": "POST",
                    "path": "/actions/setTemperatureSetpoint", "body": {"value": 40}},
                    "response": {"error": "out of range"}}]})):
            agent = dict(variant="tools", status="delivered", answer={"answers": task.expected},
                         steps=[dict(id=1, tool=tool, input=inp, output=out)])
            checks, _ = assess(task, agent, [], before, before)
            self.assertTrue(checks["accepted_actions_correct"])
            self.assertFalse(checks["attempts_correct"])
            self.assertFalse(checks["pass"])

    def test_correct_command_plus_rejected_retry_fails_exactly_once(self):
        task = Task("fixture", "", {"acted": True}, (22,), required_attempts=1)
        action = dict(action="setTemperatureSetpoint", value=22, status="applied")
        agent = dict(variant="tools", status="delivered", answer={"answers": task.expected},
                     steps=[dict(id=i, tool="set_temperature_setpoint", input={"value": 22},
                                 output={}) for i in (1, 2)])
        checks, _ = assess(task, agent, [action], {}, dict(oveTSet_activate=1, oveTSet_u=295.15))
        self.assertTrue(checks["accepted_actions_correct"])
        self.assertFalse(checks["pass"])

    def test_emitted_but_unexecuted_malformed_call_still_counts(self):
        task = Task("fixture", "", {"acted": False}, required_attempts=0)
        before = dict(oveTSet_activate=0, oveTSet_u=293.15)
        agent = dict(variant="tools", status="runtime_error", steps=[], messages=[{
            "role": "assistant", "tool_calls": [{"function": {
                "name": "set_temperature_setpoint", "arguments": "broken JSON"}}]}])
        checks, _ = assess(task, agent, [], before, before)
        self.assertEqual(checks["actuation_attempts"], 1)
        self.assertFalse(checks["attempts_correct"])
