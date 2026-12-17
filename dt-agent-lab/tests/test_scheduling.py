"""Schedule identities and runner/preview agreement, not campaign dimensions."""
import unittest

from lab.execution.benchmark import build_plan
from lab.config.configuration import ROOT, load_experiment
from lab.config.scheduling import make_schedule, validate_schedule


class SchedulingTests(unittest.TestCase):
    def test_runner_and_preview_agree_and_repetitions_preserve_conditions(self):
        experiment = load_experiment(ROOT/"config/experiment-building-gemma4-12b.json")
        plan = build_plan(experiment, repetitions=2, scenarios=["configured"])
        selection = plan["selection"]
        runner = make_schedule(selection["tasks"], selection["conditions"],
                               selection["variants"], selection["repetitions"])
        self.assertEqual(validate_schedule(runner), runner)
        self.assertEqual(runner, [{key: row[key] for key in runner[0]} for row in plan["schedule"]])
        self.assertEqual({(r["task_id"], r["condition_id"]) for r in runner if r["repetition"] == 0},
                         {(r["task_id"], r["condition_id"]) for r in runner if r["repetition"] == 1})

    def test_implicit_conditions_duplicate_identities_and_invalid_types_are_rejected(self):
        valid = dict(repetition=0, task_id="a", condition_id="b", variant="tools")
        for schedule in ([[0, "task", "tools"]], [{"task_id": "task"}], [valid, valid],
                          [dict(valid, repetition=True)], [dict(valid, condition_id="")],
                          [dict(valid, variant="claims")]):
            with self.subTest(schedule=schedule), self.assertRaises(ValueError):
                validate_schedule(schedule)
