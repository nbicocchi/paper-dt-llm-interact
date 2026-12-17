"""LM Studio transport compatibility, native tool IDs and lifecycle ownership."""
import copy
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from lab.execution.agent import run_agent
from lab.adapters.backends import inspect_lmstudio, lmstudio_chat, model_session
from lab.config.configuration import load_config
from lab.paths import ROOT


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config(ROOT / "config/experiment-building-gemma4-12b.json",
                                  "gemma4-12b-lmstudio")

    def test_profile_resolves_shared_budget_and_pins(self):
        self.assertEqual(self.config["backend"], "lmstudio")
        self.assertEqual(self.config["generation"]["num_ctx"], 16384)
        self.assertEqual(self.config["model_size_bytes"], 7556572366)
        self.assertEqual(self.config["reasoning_effort"], "none")
        self.assertNotIn("extends", self.config)

    def test_nemo_ids_match_template(self):
        config = dict(self.config, lmstudio_profile="mistral_nemo")
        messages = [
            {"role": "user", "content": "Read both values."},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": native, "type": "function",
                 "function": {"name": "read_property", "arguments": "{}"}}
                for native in ("server-long-id-first", "server-long-id-second")]},
            {"role": "tool", "tool_call_id": "server-long-id-first", "content": "first"},
            {"role": "tool", "tool_call_id": "server-long-id-second", "content": "second"},
        ]
        original = copy.deepcopy(messages)
        requests = []

        def transport(base, method, path, body, **kwargs):
            requests.append(body)
            calls = body["messages"][1]["tool_calls"]
            ids = [call["id"] for call in calls]
            self.assertEqual(len(set(ids)), len(ids))
            self.assertTrue(all(len(item) == 9 and item.isalnum() for item in ids))
            self.assertEqual([m["tool_call_id"] for m in body["messages"][2:]], ids)
            return {"choices": [{"message": {"role": "assistant", "content": "{}"},
                                 "finish_reason": "stop"}]}

        for _ in range(2):
            lmstudio_chat(config, messages, [], 42, 10, transport=transport)
        self.assertEqual(requests[0], requests[1])
        self.assertEqual(messages, original)

    def test_nemo_rejects_orphan_result(self):
        config = dict(self.config, lmstudio_profile="mistral_nemo")
        with patch("lab.adapters.backends.request") as transport:
            with self.assertRaisesRegex(ValueError, "Unknown tool-call ID"):
                lmstudio_chat(config, [
                    {"role": "tool", "tool_call_id": "orphan", "content": "{}"}
                ], [], 42, 10, transport=transport)
        transport.assert_not_called()

    def test_nemo_keeps_system_context(self):
        config = dict(self.config, lmstudio_profile="mistral_nemo")
        messages = [
            {"role": "system", "content": 'Return only {"probe":"token"}.'},
            {"role": "user", "content": "Read the probe"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "server-id", "type": "function",
                 "function": {"name": "get_probe", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "server-id", "content": "{}"},
        ]
        original = copy.deepcopy(messages)

        def transport(base, method, path, body, **kwargs):
            self.assertEqual(body["messages"][0], {
                "role": "user",
                "content": 'Return only {"probe":"token"}.\n\nRead the probe'})
            self.assertFalse(any(m["role"] == "system" for m in body["messages"]))
            return {"choices": [{"message": {"role": "assistant", "content": "{}"},
                                 "finish_reason": "stop"}]}

        for history in (messages[:2], messages):
            lmstudio_chat(config, history, [], 42, 10, transport=transport)
        self.assertEqual(messages, original)

    def test_nemotron_disables_thinking(self):
        config = dict(self.config, lmstudio_profile="nemotron_v2")
        messages = [
            {"role": "system", "content": "Domain context"},
            {"role": "user", "content": "Read the probe"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "native-id", "type": "function",
                 "function": {"name": "get_probe", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "native-id", "content": "{}"},
        ]
        original = copy.deepcopy(messages)

        def transport(base, method, path, body, **kwargs):
            sent = body["messages"]
            self.assertEqual(sent[0], messages[0])
            self.assertEqual(sent[1]["content"], "Read the probe\n/no_think")
            self.assertEqual(sent[2:], messages[2:])
            self.assertEqual(body["reasoning_effort"], "none")
            return {"choices": [{"message": {"role": "assistant", "content": "{}"},
                                 "finish_reason": "stop"}]}

        lmstudio_chat(config, messages, [], 42, 10, transport=transport)
        self.assertEqual(messages, original)

    def test_nemotron_keeps_high_policy(self):
        config = dict(self.config, lmstudio_profile="nemotron_v2", reasoning_effort="high")
        messages = [{"role": "user", "content": "Read"}]

        def transport(base, method, path, body, **kwargs):
            self.assertEqual(body["messages"], messages)
            return {"choices": [{"message": {"role": "assistant", "content": "{}"},
                                 "finish_reason": "stop"}]}

        lmstudio_chat(config, messages, [], 42, 10, transport=transport)

    @patch("lab.adapters.backends.request")
    @patch("lab.adapters.sandbox.public_request", return_value={"value": 21.375})
    def test_native_tool_round_trip_and_unchanged_prompt(self, public, request):
        request.side_effect = [
            {"choices": [{"message": {"role": "assistant", "content": "",
                                     "tool_calls": [{"id": "native-123", "type": "function",
                                                    "function": {"name": "read_property",
                                                                 "arguments": '{"key":"zoneTemperature"}'}}]},
                          "finish_reason": "tool_calls"}]},
            {"choices": [{"message": {"role": "assistant",
                                     "content": '{"answers":{"temperature_c":21.375}}'},
                          "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 100, "completion_tokens": 20}},
        ]
        result = run_agent(self.config, "http://dt", "Read", "tools", 43, tolerance=0.02)
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(public.call_count, 1)
        first = request.call_args_list[0].args[3]
        self.assertEqual(first["seed"], 43)
        self.assertEqual(first["max_tokens"], self.config["generation"]["num_predict"])
        self.assertEqual(first["reasoning_effort"], "none")
        self.assertNotIn("response_format", first)
        second = request.call_args_list[1].args[3]
        self.assertEqual(second["messages"][-1]["tool_call_id"], "native-123")
        self.assertNotIn("tool_name", second["messages"][-1])
        self.assertEqual(result["generations"][-1]["usage"]["completion_tokens"], 20)
        self.assertIn("raw_response", result["generations"][0])

    def test_missing_tool_id_and_unmapped_parameters_fail_closed(self):
        def transport(*args, **kwargs):
            return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                {"function": {"name": "read_property", "arguments": "{}"}}]}}]}
        with self.assertRaisesRegex(ValueError, "IDs"):
            lmstudio_chat(self.config, [], [], 42, 10, transport=transport)
        self.config["generation"]["unknown_setting"] = 1
        with self.assertRaisesRegex(ValueError, "Unmapped"):
            lmstudio_chat(self.config, [], [], 42, 10, transport=transport)

    def test_identity_and_reasoning_mismatch_are_rejected(self):
        model = {"key": self.config["model"], "selected_variant": self.config["model_variant"],
                 "size_bytes": self.config["model_size_bytes"],
                  "quantization": {"name": self.config["quantization"]},
                 "capabilities": {"trained_for_tool_use": True,
                                  "reasoning": {"allowed_options": ["on"], "default": "on"}}}
        transport = lambda *a, **k: {"models": [model]}
        with self.assertRaisesRegex(RuntimeError, "cannot disable"):
            inspect_lmstudio(self.config, transport=transport)
        model["capabilities"]["reasoning"]["allowed_options"].append("off")
        inspect_lmstudio(self.config, transport=transport)
        model["size_bytes"] += 1
        with self.assertRaisesRegex(RuntimeError, "model_size_bytes"):
            inspect_lmstudio(self.config, transport=transport)

    def test_tool_support_metadata_does_not_gate_inspection(self):
        model = {"key": self.config["model"], "selected_variant": self.config["model_variant"],
                 "size_bytes": self.config["model_size_bytes"],
                 "quantization": {"name": self.config["quantization"]}}
        for capabilities in ({"trained_for_tool_use": False},
                             {"trained_for_tool_use": True}, {}, None):
            with self.subTest(capabilities=capabilities):
                if capabilities is None:
                    model.pop("capabilities", None)
                else:
                    model["capabilities"] = capabilities
                info = inspect_lmstudio(
                    self.config, transport=lambda *a, **k: {"models": [model]})
                self.assertEqual(info["model"], model)
                model["size_bytes"] += 1
                with self.assertRaisesRegex(RuntimeError, "model_size_bytes"):
                    inspect_lmstudio(
                        self.config, transport=lambda *a, **k: {"models": [model]})
                model["size_bytes"] -= 1

    def test_imported_model_requires_explicit_unknown_metadata_and_size_pin(self):
        config = dict(self.config, model="fixture-import", model_variant=None,
                      quantization=None, model_size_bytes=123456)
        model = {"key": config["model"], "publisher": "ollama",
                 "size_bytes": config["model_size_bytes"], "quantization": None,
                 "capabilities": {"trained_for_tool_use": True,
                                  "reasoning": {"allowed_options": ["on", "off"]}}}
        transport = lambda *a, **k: {"models": [model]}
        info = inspect_lmstudio(config, transport=transport)
        self.assertIn("unavailable", info["weight_provenance"])
        del config["model_variant"]
        with self.assertRaisesRegex(RuntimeError, "model_variant"):
            inspect_lmstudio(config, transport=transport)
        config["model_variant"] = None
        model["size_bytes"] += 1
        with self.assertRaisesRegex(RuntimeError, "model_size_bytes"):
            inspect_lmstudio(config, transport=transport)
        model["size_bytes"] -= 1
        model["publisher"] = "qwen"
        with self.assertRaisesRegex(RuntimeError, "model_variant"):
            inspect_lmstudio(config, transport=transport)

    def test_missing_server_variant_needs_opt_in_and_keeps_size_quantization_pins(self):
        config = dict(self.config, model_variant=None, allow_missing_variant=True)
        model = {"key": config["model"], "publisher": "fixture",
                 "size_bytes": config["model_size_bytes"],
                 "quantization": {"name": config["quantization"]},
                 "capabilities": {"trained_for_tool_use": True}}
        transport = lambda *a, **k: {"models": [model]}
        info = inspect_lmstudio(config, transport=transport)
        self.assertIn("server variant unavailable", info["weight_provenance"])
        self.assertEqual(info["reasoning_capabilities"], {})
        config["allow_missing_variant"] = False
        with self.assertRaisesRegex(RuntimeError, "model_variant"):
            inspect_lmstudio(config, transport=transport)
        config["allow_missing_variant"] = True
        model["size_bytes"] += 1
        with self.assertRaisesRegex(RuntimeError, "model_size_bytes"):
            inspect_lmstudio(config, transport=transport)
        model["size_bytes"] -= 1
        model["quantization"]["name"] = "different"
        with self.assertRaisesRegex(RuntimeError, "quantization"):
            inspect_lmstudio(config, transport=transport)
        model["quantization"]["name"] = config["quantization"]
        model["selected_variant"] = "now-exposed-variant"
        with self.assertRaisesRegex(RuntimeError, "model_variant"):
            inspect_lmstudio(config, transport=transport)

    @patch("lab.adapters.backends.inspect_lmstudio", return_value={"model": {"loaded_instances": []}})
    @patch("lab.adapters.backends.request")
    def test_owned_instance_unloaded_on_exception(self, request, inspect):
        original = self.config["model"]
        request.side_effect = [
            {"instance_id": "owned-instance", "load_config": {
                "context_length": self.config["generation"]["num_ctx"]}},
            {"instance_id": "owned-instance"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "deliberate"):
                with model_session(self.config, Path(directory)):
                    self.assertEqual(self.config["model"], "owned-instance")
                    raise RuntimeError("deliberate")
            self.assertTrue((Path(directory) / "model-unload.json").exists())
        self.assertEqual(self.config["model"], original)
        self.assertEqual(request.call_args.args[2], "/api/v1/models/unload")

    @patch("lab.adapters.backends.inspect_lmstudio", return_value={"model": {"loaded_instances": [{}]}})
    @patch("lab.adapters.backends.request")
    def test_user_owned_model_is_not_evicted(self, request, inspect):
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(RuntimeError):
            with model_session(self.config, Path(directory)):
                self.fail("Must not enter")
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
