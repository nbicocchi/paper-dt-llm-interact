"""Offline agent-loop tests: no Ollama, Docker or BOPTEST required."""
import copy
import unittest
from unittest.mock import patch

from lab.agent import run_agent

CONFIG = {
    "model": "mock", "ollama_url": "http://unused", "generation": {},
    "thinking": False, "task_timeout_seconds": 30, "request_timeout_seconds": 10,
    "max_model_turns": 8, "max_tool_calls": 8, "validation_retries": 1,
}


def message(content="", calls=None):
    return {"message": {"role": "assistant", "content": content,
                        **({"tool_calls": calls} if calls else {})}}


def call(name, arguments):
    return {"function": {"name": name, "arguments": arguments}}


class AgentTests(unittest.TestCase):
    @patch("lab.agent.public_request", return_value={"value": 18})
    @patch("lab.agent.request")
    def test_validated_repairs_missing_citation(self, model, public):
        model.side_effect = [
            message(calls=[call("read_property", {"key": "zoneTemperature"})]),
            message(calls=[call("declare_claim", {"key": "temperature", "value": 18, "evidence_steps": [1]})]),
            message('{"answers":{"temperature":18}}'),
            message('{"answers":{"temperature":18},"claim_keys":["temperature"]}'),
        ]
        result = run_agent(CONFIG, "http://unused", "Read temperature", "validated", 42)
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(result["retries"], 1)
        self.assertEqual(result["structural_issues"], [])

    @patch("lab.agent.request")
    def test_claims_only_does_not_retry_or_gate(self, model):
        model.return_value = message('{"answers":{"temperature":18}}')
        result = run_agent(CONFIG, "http://unused", "Read temperature", "claims", 42)
        self.assertEqual(result["status"], "delivered")
        self.assertTrue(result["structural_issues"])
        self.assertEqual(model.call_count, 1)

    @patch("lab.agent.request")
    def test_gate_preserves_rejected_text(self, model):
        model.return_value = message('{"answers":{"temperature":18}}')
        result = run_agent(CONFIG, "http://unused", "Read temperature", "validated", 42)
        self.assertEqual(result["status"], "blocked")
        self.assertIsNone(result["delivered_answer"])
        self.assertEqual(result["answer"]["answers"]["temperature"], 18)

    @patch("lab.agent.request")
    def test_code_variant_has_no_dt_tools(self, model):
        model.return_value = message('{"answers":{"temperature":18}}')
        run_agent(CONFIG, "http://unused", "Read temperature", "code", 42)
        payload = model.call_args.args[3]
        self.assertEqual([t["function"]["name"] for t in payload["tools"]], ["execute_python"])

    @patch("lab.agent.public_request", return_value={"value": 18})
    @patch("lab.agent.request")
    def test_claim_can_be_revised_without_losing_trace(self, model, public):
        model.side_effect = [
            message(calls=[call("read_property", {"key": "zoneTemperature"})]),
            message(calls=[call("declare_claim", {"key": "t", "value": "18", "evidence_steps": [1]})]),
            message(calls=[call("declare_claim", {"key": "t", "value": 18, "evidence_steps": [1]})]),
            message('{"answers":{"t":18},"claim_keys":["t"]}'),
        ]
        result = run_agent(copy.deepcopy(CONFIG), "http://unused", "Read temperature", "validated", 42)
        self.assertEqual(len(result["claims"]), 1)
        self.assertEqual(len(result["steps"]), 3)
        self.assertEqual(result["status"], "delivered")

    @patch("lab.agent.request")
    def test_claims_duplicate_json_is_not_delivered_or_repaired(self, model):
        model.return_value = message(
            '{"answers":{"t":18},"declare_claim":{"key":"t"},"declare_claim":{"key":"t"}}')
        result = run_agent(CONFIG, "http://unused", "Read temperature", "claims", 42)
        self.assertEqual(result["status"], "invalid_format")
        self.assertIsNone(result["answer"])
        self.assertEqual(result["claims"], [])
        self.assertEqual(model.call_count, 1)

    @patch("lab.agent.request")
    def test_validated_retries_and_blocks_duplicate_keys_without_resolving_them(self, model):
        model.return_value = message('{"answers":{"t":18,"t":18},"claim_keys":["t"]}')
        result = run_agent(CONFIG, "http://unused", "Read temperature", "validated", 42)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["retries"], 1)
        self.assertIsNone(result["answer"])
        self.assertEqual(model.call_count, 2)
        self.assertIn('"t":18,"t":18', result["attempts"][-1]["raw"])

    @patch("lab.agent.public_request")
    @patch("lab.agent.request")
    def test_duplicate_tool_arguments_cannot_silently_choose_an_action_value(self, model, public):
        model.return_value = message(calls=[
            call("set_temperature_setpoint", '{"value":22,"value":30}')])
        result = run_agent(CONFIG, "http://unused", "Set 22", "tools", 42)
        self.assertEqual(result["status"], "runtime_error")
        self.assertIn("Duplicate JSON key", result["error"])
        public.assert_not_called()


if __name__ == "__main__":
    unittest.main()
