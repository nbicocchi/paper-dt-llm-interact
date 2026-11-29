"""Verify the physical lifecycle request contract; mocks do not simulate a building."""
import unittest
from unittest.mock import patch

from lab.configuration import ROOT, load_config
from lab.runtime import prepare
from lab.scenarios import apply_scenario


class RuntimeTests(unittest.TestCase):
    @patch("lab.runtime.boptest")
    def test_each_selected_scenario_reinitializes_then_prepares_a_full_hour(self, api):
        base = load_config(ROOT/"config/experiment-building-gemma4-12b.json")
        for scenario, start in (("configured", 604800), ("hot_afternoon", 19153800)):
            api.reset_mock()
            api.return_value = {"time": start+3600}
            config = apply_scenario(base, scenario)
            self.assertEqual(prepare(config, "allocated-test"), {"time": start+3600})
            calls = api.call_args_list
            self.assertEqual(calls[0].args[1:], (
                "PUT", "/initialize/allocated-test", {"start_time": start, "warmup_period": 86400}))
            self.assertEqual(calls[1].args[1:], ("PUT", "/step/allocated-test", {"step": 300}))
            self.assertEqual(len(calls), 14)
            self.assertTrue(all(c.args[1:] == ("POST", "/advance/allocated-test", {}) for c in calls[2:]))
