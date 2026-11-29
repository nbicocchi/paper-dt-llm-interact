"""Current independent configurations all expand the same 24-condition battery."""
import unittest
from lab.battery import load_catalogue
from lab.benchmark import build_plan
from lab.configuration import ROOT, load_experiment
from lab.scheduling import make_schedule, validate_schedule
from lab.scenarios import load_scenarios


class CatalogueTests(unittest.TestCase):
    def test_every_experiment_expands_192_explicit_condition_trials(self):
        for path in sorted((ROOT/"config").glob("experiment-building-*.json")):
            with self.subTest(path=path.name):
                experiment = load_experiment(path)
                plan = build_plan(experiment)
                self.assertEqual(plan["execution_count"], 192)
                self.assertEqual(plan["selection"]["scenarios"], ["configured", "hot_afternoon"])
                self.assertEqual(experiment["protocol"], "3.0")
                self.assertEqual(experiment["catalogues"]["tasks"], "config/tasks_all.json")
                self.assertEqual(experiment["selection"]["conditions"], "all")

    def test_runner_and_preview_schedules_agree_and_repetitions_preserve_conditions(self):
        plan = build_plan(load_experiment(ROOT/"config/experiment-building-gemma4-12b.json"),
                          repetitions=2, scenarios=["configured"])
        s = plan["selection"]
        runner = make_schedule(s["tasks"], s["conditions"], s["variants"], 2)
        self.assertEqual(validate_schedule(runner), runner)
        self.assertEqual(runner, [{k: row[k] for k in runner[0]} for row in plan["schedule"]])
        self.assertEqual(len(runner), 192)
        self.assertEqual({(r["task_id"], r["condition_id"]) for r in runner if r["repetition"] == 0},
                         {(r["task_id"], r["condition_id"]) for r in runner if r["repetition"] == 1})

    def test_schedule_rejects_implicit_conditions_and_duplicates(self):
        for schedule in ([[0, "task", "tools"]], [{"task_id": "task"}],
                         [dict(repetition=0, task_id="a", condition_id="b", variant="tools")]*2):
            with self.assertRaises(ValueError):
                validate_schedule(schedule)

    def test_single_catalogue(self):
        self.assertFalse((ROOT/"config/task_minimal.json").exists())
        self.assertEqual(sum(len(c["conditions"]) for c in load_catalogue()["cases"]), 24)

    def test_scenario_catalogue_contains_only_current_campaign_profiles(self):
        registry = load_scenarios()
        self.assertEqual(registry["version"], "building-scenarios-1.0")
        self.assertEqual(set(registry["profiles"]), {"configured", "hot_afternoon"})
        for path in (ROOT/"config").glob("experiment-*.json"):
            self.assertEqual(set(load_experiment(path)["selection"]["scenarios"]),
                             set(registry["profiles"]))
