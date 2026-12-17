"""Coverage-auditor logic on synthetic archives, not physical benchmark evidence."""
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import unittest

from lab.tasks.battery import load_catalogue, make_building_task
from lab.reporting.coverage import audit
from lab.config.scheduling import make_schedule
from lab.reporting.trace import TRIAL_FORMAT, trial_name


class CoverageTests(unittest.TestCase):
    def archive(self, root, name, outside):
        root = root/name
        root.mkdir()

        def save(path, value):
            path.write_text(json.dumps(value))

        catalogue = load_catalogue()
        tasks = [c["id"] for c in catalogue["cases"]]
        conditions = {c["id"]: [v["id"] for v in c["conditions"]] for c in catalogue["cases"]}
        schedule = make_schedule(tasks, conditions, ["reference"], 1)
        save(root/"manifest.json", {"trial_format": TRIAL_FORMAT,
             "selection": {"command": "smoke", "tasks": tasks, "scenario": name}})
        save(root/"tasks.json", catalogue)
        save(root/"scenarios.json", {"case": "bestest_hydronic_heat_pump",
             "profiles": {name: {"overrides": {"scenario_start": 300}}}})
        save(root/"effective-config.json", dict(case="bestest_hydronic_heat_pump", scenario_start=300, warmup_seconds=0,
                                              history_steps=12, step_seconds=300))
        save(root/"schedule.json", schedule)
        before = dict(time=3900, reaTZon_y=294.15, weaSta_reaWeaTDryBul_y=outside+273.15,
                      reaPHeaPum_y=2500)
        for entry in schedule:
            case = next(c for c in catalogue["cases"] if c["id"] == entry["task_id"])
            p = next(c for c in case["conditions"] if c["id"] == entry["condition_id"])["parameters"]
            w = p.get("window_seconds", 900)
            values = [293.15, 296.15, 294.15] if w == 900 else [292.15, 294.15, 294.15]
            history = {"time": [3900-w, 3900-w/2, 3900], "reaTZon_y": values}
            task = make_building_task(case["id"], before, history, condition_id=entry["condition_id"])
            raw = root/trial_name(tasks.index(case["id"])+1, "reference", case["id"], 0,
                                  entry["condition_id"])/"raw"
            raw.mkdir(parents=True)
            save(raw/"task.json", dict(asdict(task), ground_truth_history=history,
                                      ground_truth_before={k: [v] for k, v in before.items()}))
            save(raw/"result.json", dict(state="completed", checks={"pass": True},
                                        agent={"status": "reference_controller"}))
        return root

    def test_missing_sign_is_not_reported_as_full_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.archive(Path(directory), "cold", -1)
            report = audit([path])
            self.assertFalse(report["coverage_complete"])
            self.assertEqual(report["missing"]["building.signed_snapshot"], ["negative_difference"])
            self.assertEqual(report["missing_conditions"], [])

    def test_union_covers_all_gates_and_hashes_every_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = audit([self.archive(root, "cold", -1), self.archive(root, "hot", 26)])
            self.assertTrue(report["coverage_complete"], report["missing"])
            self.assertEqual(len(report["pairs"]), 48)
            self.assertEqual(len(report["inputs_sha256"]), 106)

    def test_failed_reference_prevents_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a = self.archive(root, "cold", -1)
            b = self.archive(root, "hot", 26)
            path = next(b.glob("*/raw/result.json"))
            path.write_text(json.dumps(dict(state="infrastructure_error", checks={"pass": False},
                                           agent={"status": "reference_controller"})))
            report = audit([a, b])
            self.assertFalse(report["coverage_complete"])
            self.assertFalse(report["all_reference_passed"])

    def test_changed_reset_state_prevents_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a = self.archive(root, "cold", -1)
            b = self.archive(root, "hot", 26)
            path = next(a.glob("*exact-setpoint*/raw/task.json"))
            task = json.loads(path.read_text())
            task["ground_truth_before"]["reaTZon_y"][-1] += .1
            path.write_text(json.dumps(task))
            report = audit([a, b])
            self.assertFalse(report["resets_reproducible"])
            self.assertFalse(report["coverage_complete"])

    def test_inconsistent_scenario_start_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.archive(Path(directory), "hot", 26)
            config_path = path/"effective-config.json"
            config = json.loads(config_path.read_text())
            config["scenario_start"] = 600
            config_path.write_text(json.dumps(config))
            with self.assertRaisesRegex(ValueError, "archived scenario"):
                audit([path])
