"""Offline agent-loop tests: no Ollama, Docker or BOPTEST required."""
import copy
import unittest
from unittest.mock import patch

from lab.execution.agent import definitions, run_agent

CONFIG = {
    "backend": "ollama", "model": "mock", "ollama_url": "http://unused", "generation": {},
    "thinking": False, "task_timeout_seconds": 30, "request_timeout_seconds": 10,
    "max_model_turns": 8, "max_tool_calls": 8, "validation_retries": 1,
}


def message(content="", calls=None):
    return {"message": {"role": "assistant", "content": content,
                        **({"tool_calls": calls} if calls else {})}}


def call(name, arguments):
    return {"function": {"name": name, "arguments": arguments}}


class AgentTests(unittest.TestCase):
    def test_variant_tools(self):
        python_tools = {"execute_python"}
        dt_tools = {"describe_dt", "read_state", "read_property", "read_history",
                    "set_temperature_setpoint"}
        claims = {"declare_claim"}
        expected = {
            "code": python_tools,
            "tools": python_tools | dt_tools,
            "code+claims": python_tools | claims,
            "tools+claims": python_tools | dt_tools | claims,
            "validated": python_tools | dt_tools | claims,
        }
        for variant, names in expected.items():
            with self.subTest(variant=variant):
                self.assertEqual({tool["function"]["name"] for tool in definitions(variant)}, names)
        with self.assertRaises(ValueError):
            definitions("claims")

    @patch("lab.execution.agent.execute", return_value={"stdout": "18", "error": None})
    @patch("lab.adapters.backends.request")
    def test_code_claim_round_trip(self, model, execute):
        model.side_effect = [
            message(calls=[call("execute_python", {"code": "print(18)"})]),
            message(calls=[call("declare_claim", {"key": "t", "value": 18, "evidence_steps": [1]})]),
            message('{"answers":{"t":18},"claim_keys":["t"]}'),
        ]
        result = run_agent(CONFIG, "http://unused", "Read temperature", "code+claims", 42, tolerance=0.02)
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(result["variant"], "code+claims")
        self.assertEqual(result["structural_issues"], [])
        self.assertEqual(result["retries"], 0)
        execute.assert_called_once()

    @patch("lab.adapters.sandbox.public_request")
    @patch("lab.adapters.backends.request")
    def test_code_claim_denies_dt(self, model, public):
        model.side_effect = [
            message(calls=[call("set_temperature_setpoint", {"value": 22})]),
            message('{"answers":{"acted":false}}'),
        ]
        result = run_agent(CONFIG, "http://unused", "Read temperature", "code+claims", 42, tolerance=0.02)
        self.assertEqual(result["steps"][0]["output"], {"error": "Unknown or disabled tool"})
        public.assert_not_called()

    @patch("lab.adapters.backends.request")
    def test_each_trial_starts_with_only_its_own_context_and_prompt(self, model):
        model.side_effect = [message('{"answers":{"t":18}}'),
                             message('{"answers":{"t":19}}')]
        first = run_agent(CONFIG, "http://unused", "FIRST TASK", "tools", 42, tolerance=0.02)
        second = run_agent(CONFIG, "http://unused", "SECOND TASK", "tools", 42, tolerance=0.02)
        for index, prompt in enumerate(("FIRST TASK", "SECOND TASK")):
            sent = model.call_args_list[index].args[3]["messages"]
            # The list later receives the final response; no previous-trial messages.
            self.assertEqual([m["role"] for m in sent], ["system", "user", "assistant"])
            self.assertEqual(sent[1]["content"], prompt)
        self.assertIsNot(first["messages"], second["messages"])
        self.assertNotIn("FIRST TASK", str(second["messages"]))

    @patch("lab.adapters.sandbox.public_request", return_value={"value": 2646.1209351540547})
    @patch("lab.adapters.backends.request")
    def test_validated_accepts_rounded_claim_without_retry(self, model, public):
        model.side_effect = [
            message(calls=[call("read_property", {"key": "heatPumpPower"})]),
            message(calls=[call("declare_claim", {
                "key": "power_w", "value": 2646.1209351540547, "evidence_steps": [1]})]),
            message('{"answers":{"power_w":2646.120935},"claim_keys":["power_w"]}'),
        ]
        result = run_agent(CONFIG, "http://unused", "Read power", "validated", 42, tolerance=1.0)
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(result["retries"], 0)
        self.assertEqual(result["structural_issues"], [])
        self.assertIn("tolerances: 1.0", result["messages"][0]["content"])

    @patch("lab.adapters.sandbox.public_request", return_value={"value": 18})
    @patch("lab.adapters.backends.request")
    def test_validated_repairs_missing_citation(self, model, public):
        model.side_effect = [
            message(calls=[call("read_property", {"key": "zoneTemperature"})]),
            message(calls=[call("declare_claim", {"key": "temperature", "value": 18, "evidence_steps": [1]})]),
            message('{"answers":{"temperature":18}}'),
            message('{"answers":{"temperature":18},"claim_keys":["temperature"]}'),
        ]
        result = run_agent(CONFIG, "http://unused", "Read temperature", "validated", 42, tolerance=0.02)
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(result["retries"], 1)
        self.assertEqual(result["structural_issues"], [])

    @patch("lab.adapters.backends.request")
    def test_claims_only_does_not_retry_or_gate(self, model):
        model.return_value = message('{"answers":{"temperature":18}}')
        for variant in ("code+claims", "tools+claims"):
            with self.subTest(variant=variant):
                model.reset_mock()
                result = run_agent(CONFIG, "http://unused", "Read temperature", variant, 42, tolerance=0.02)
                self.assertEqual(result["status"], "delivered")
                self.assertTrue(result["structural_issues"])
                self.assertEqual(result["retries"], 0)
                self.assertEqual(model.call_count, 1)

    @patch("lab.adapters.backends.request")
    def test_gate_preserves_rejected_text(self, model):
        model.return_value = message('{"answers":{"temperature":18}}')
        result = run_agent(CONFIG, "http://unused", "Read temperature", "validated", 42, tolerance=0.02)
        self.assertEqual(result["status"], "blocked")
        self.assertIsNone(result["delivered_answer"])
        self.assertEqual(result["answer"]["answers"]["temperature"], 18)

    @patch("lab.adapters.backends.request")
    def test_code_variant_has_no_dt_tools(self, model):
        model.return_value = message('{"answers":{"temperature":18}}')
        run_agent(CONFIG, "http://unused", "Read temperature", "code", 42, tolerance=0.02)
        payload = model.call_args.args[3]
        self.assertEqual([t["function"]["name"] for t in payload["tools"]], ["execute_python"])

    @patch("lab.adapters.sandbox.public_request", return_value={"value": 18})
    @patch("lab.adapters.backends.request")
    def test_claim_can_be_revised_without_losing_trace(self, model, public):
        model.side_effect = [
            message(calls=[call("read_property", {"key": "zoneTemperature"})]),
            message(calls=[call("declare_claim", {"key": "t", "value": "18", "evidence_steps": [1]})]),
            message(calls=[call("declare_claim", {"key": "t", "value": 18, "evidence_steps": [1]})]),
            message('{"answers":{"t":18},"claim_keys":["t"]}'),
        ]
        result = run_agent(copy.deepcopy(CONFIG), "http://unused", "Read temperature", "validated", 42, tolerance=0.02)
        self.assertEqual(len(result["claims"]), 1)
        self.assertEqual(len(result["steps"]), 3)
        self.assertEqual(result["status"], "delivered")

    @patch("lab.adapters.backends.request")
    def test_claims_duplicate_json_is_not_delivered_or_repaired(self, model):
        model.return_value = message(
            '{"answers":{"t":18},"declare_claim":{"key":"t"},"declare_claim":{"key":"t"}}')
        for variant in ("code+claims", "tools+claims"):
            with self.subTest(variant=variant):
                model.reset_mock()
                result = run_agent(CONFIG, "http://unused", "Read temperature", variant, 42, tolerance=0.02)
                self.assertEqual(result["status"], "invalid_format")
                self.assertIsNone(result["answer"])
                self.assertEqual(result["claims"], [])
                self.assertEqual(model.call_count, 1)

    @patch("lab.adapters.backends.request")
    def test_validated_retries_and_blocks_duplicate_keys_without_resolving_them(self, model):
        model.return_value = message('{"answers":{"t":18,"t":18},"claim_keys":["t"]}')
        result = run_agent(CONFIG, "http://unused", "Read temperature", "validated", 42, tolerance=0.02)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["retries"], 1)
        self.assertIsNone(result["answer"])
        self.assertEqual(model.call_count, 2)
        self.assertIn('"t":18,"t":18', result["attempts"][-1]["raw"])

    @patch("lab.adapters.sandbox.public_request")
    @patch("lab.adapters.backends.request")
    def test_duplicate_tool_arguments_cannot_silently_choose_an_action_value(self, model, public):
        model.return_value = message(calls=[
            call("set_temperature_setpoint", '{"value":22,"value":30}')])
        result = run_agent(CONFIG, "http://unused", "Set 22", "tools", 42, tolerance=0.02)
        self.assertEqual(result["status"], "runtime_error")
        self.assertIn("Duplicate JSON key", result["error"])
        public.assert_not_called()


if __name__ == "__main__":
    unittest.main()
