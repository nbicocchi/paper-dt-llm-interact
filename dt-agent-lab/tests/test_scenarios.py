"""Profiles alter simulator initialization only, never oracle observations."""
import copy
import unittest

from lab.paths import ROOT
from lab.config.configuration import load_config
from lab.config.scenarios import apply_scenario, load_scenarios, validate_scenarios


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config(ROOT / "config/experiment-building-gemma4-12b.json")

    def test_configured_profile_preserves_custom_configuration(self):
        self.config["scenario_start"] = 123456
        self.assertEqual(apply_scenario(self.config, "configured"), self.config)

    def test_only_start_time_changes_without_mutating_input(self):
        original = copy.deepcopy(self.config)
        for name in load_scenarios()["profiles"]:
            effective = apply_scenario(self.config, name)
            self.assertEqual(self.config, original)
            for key in original:
                if key != "scenario_start":
                    self.assertEqual(effective[key], original[key])
            effective["generation"]["seed"] = 999
            self.assertEqual(self.config, original)

    def test_unknown_profile_and_wrong_case_are_rejected(self):
        with self.assertRaises(ValueError):
            apply_scenario(self.config, "unknown")
        self.config["case"] = "another_case"
        for name in ("configured", "hot_afternoon"):
            with self.assertRaises(ValueError):
                apply_scenario(self.config, name)

    def test_selected_scenarios_have_exact_physical_preparation(self):
        for name, start, final in (("configured", 604800, 608400),
                                   ("hot_afternoon", 19153800, 19157400)):
            effective = apply_scenario(self.config, name)
            self.assertEqual(effective["scenario_start"], start)
            self.assertEqual(effective["warmup_seconds"], 86400)
            self.assertEqual(effective["history_steps"] * effective["step_seconds"], 3600)
            self.assertEqual(start + effective["history_steps"] * effective["step_seconds"], final)

    def test_malformed_profiles_are_rejected_before_use(self):
        for override in (None, [], {"reaTZon_y": 294.15}, {"history_steps": 1},
                         {"scenario_start": True}, {"scenario_start": -1},
                         {"scenario_start": 1.5}, {"scenario_start": float("nan")}):
            registry = copy.deepcopy(load_scenarios())
            registry["profiles"]["hot_afternoon"]["overrides"] = override
            with self.subTest(override=override), self.assertRaises(ValueError):
                apply_scenario(self.config, "hot_afternoon", registry=registry)
        registry = load_scenarios()
        registry["profiles"]["configured"]["overrides"] = {"scenario_start": 0}
        with self.assertRaises(ValueError):
            validate_scenarios(registry)
