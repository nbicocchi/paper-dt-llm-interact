"""Full and focused task catalogues share exactly the same task definitions."""
import copy
import unittest

from lab.battery import FORMS, load_catalogue, make_building_task, validate_catalogue
from lab.benchmark import build_plan
from lab.configuration import ROOT, load_experiment


class CatalogueTests(unittest.TestCase):
    def test_minimal_cases_are_unchanged_members_of_full_catalogue(self):
        full = load_catalogue(ROOT / "config/tasks_all.json")
        minimal = load_catalogue(ROOT / "config/task_minimal.json")
        self.assertEqual(len(full["cases"]), 10)
        self.assertEqual(len(minimal["cases"]), 6)
        self.assertEqual(minimal["domains"], full["domains"])
        by_id = {case["id"]: case for case in full["cases"]}
        for case in minimal["cases"]:
            self.assertEqual(case, by_id[case["id"]])
            for form in FORMS:
                before = {"reaTZon_y": 294.15, "reaPHeaPum_y": 2000}
                history = {"time": [0, 300], "reaTZon_y": [293.15, 294.15]}
                self.assertEqual(
                    make_building_task(case["id"], before, history, form, catalogue=minimal),
                    make_building_task(case["id"], before, history, form, catalogue=full))

    def test_llama_uses_all_ten_tasks_in_all_four_variants(self):
        experiment = load_experiment(ROOT / "config/experiment-building-llama32-3b.json")
        self.assertEqual(experiment["catalogues"]["tasks"], "config/tasks_all.json")
        self.assertEqual(experiment["selection"]["tasks"], "all")
        plan = build_plan(experiment)
        self.assertEqual(plan["execution_count"], 40)
        tasks = {case["id"] for case in load_catalogue(ROOT / "config/tasks_all.json")["cases"]}
        self.assertEqual({(row["task_id"], row["variant"]) for row in plan["schedule"]},
                         {(task, variant) for task in tasks
                          for variant in ("code", "tools", "claims", "validated")})

    def test_empty_and_duplicate_catalogues_are_rejected(self):
        catalogue = load_catalogue(ROOT / "config/task_minimal.json")
        for cases in ([], [catalogue["cases"][0], catalogue["cases"][0]]):
            invalid = copy.deepcopy(catalogue)
            invalid["cases"] = cases
            with self.assertRaises(ValueError):
                validate_catalogue(invalid)

    def test_gemma_main_battery_matches_llama_dimensions_and_budgets(self):
        llama = load_experiment(ROOT / "config/experiment-building-llama32-3b.json")
        gemma = load_experiment(ROOT / "config/experiment-building-gemma4-12b.json")
        self.assertEqual(gemma["runtime"], llama["runtime"])
        self.assertEqual(gemma["catalogues"], llama["catalogues"])
        for key in ("tasks", "scenarios", "request_forms", "variants", "repetitions"):
            self.assertEqual(gemma["selection"][key], llama["selection"][key])
        self.assertEqual(build_plan(gemma)["execution_count"], 40)
        self.assertEqual(gemma["models"][0]["reasoning_effort"], "none")

    def test_plan_is_ordered_by_task_then_variant(self):
        experiment = load_experiment(ROOT / "config/experiment-building-gemma4-12b.json")
        plan = build_plan(experiment, repetitions=2)
        tasks = [case["id"] for case in load_catalogue(ROOT / "config/tasks_all.json")["cases"]]
        self.assertEqual(
            [(row["repetition"], row["task_id"], row["variant"]) for row in plan["schedule"]],
            [(rep, task, variant) for rep in range(2) for task in tasks
             for variant in ("code", "tools", "claims", "validated")])

    def test_every_current_experiment_uses_main_battery(self):
        paths = sorted((ROOT / "config").glob("experiment-building-*.json"))
        self.assertGreaterEqual(len(paths), 6)
        for path in paths:
            with self.subTest(config=path.name):
                experiment = load_experiment(path)
                self.assertEqual(experiment["catalogues"]["tasks"], "config/tasks_all.json")
                self.assertEqual(build_plan(experiment)["execution_count"], 40)
        self.assertFalse((ROOT / "config/experiment-building-bonsai-27b.json").exists())
        self.assertFalse((ROOT / "config/experiment-building-rnj-1.json").exists())
