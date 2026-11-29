"""Offline orchestration tests; mocked transports are not physical benchmarks."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lab.agent import VARIANTS
from lab.battery import load_catalogue
from lab.budget import Budget
from lab.configuration import ROOT, load_experiment
from lab.evaluation import assess
from lab.orchestration import external_plan, run_orchestrated, validate_plan
from lab.tasks import Task


CONFIG = {
    "backend": "ollama", "model": "mock", "ollama_url": "http://unused",
    "generation": {"num_predict": 2048}, "thinking": False,
    "task_timeout_seconds": 30, "request_timeout_seconds": 10,
    "max_model_turns": 12, "max_tool_calls": 24, "validation_retries": 1,
    "orchestration": {"planner": "external", "max_steps": 8, "max_output_tokens": 24576},
}


def response(content="", name=None, args=None):
    message = {"role": "assistant", "content": content}
    if name:
        message["tool_calls"] = [{"function": {"name": name, "arguments": args}}]
    return {"message": message, "eval_count": 10}


def answer(values, claims=False):
    return response(json.dumps({"answers": values,
                                **({"claim_keys": list(values)} if claims else {})}))


def plan_step(name="read", keys=None, deps=None, when=None):
    return {"id": name, "instruction": "Read the requested property.",
            "answer_keys": keys or ["power_w"], "depends_on": deps or [], "when": when}


class OrchestrationTests(unittest.TestCase):
    def test_external_templates_cover_exactly_the_current_catalogue(self):
        for case in load_catalogue()["cases"]:
            with self.subTest(case=case["id"]):
                plan = validate_plan(external_plan(case["id"], case["prompt"]), 8)
                self.assertTrue(plan["steps"])
                self.assertNotIn("expected", json.dumps(plan))
                self.assertEqual(len(plan["steps"]), len(case["external_phases"]))
                provided_keys = {key for step in plan["steps"] for key in step["answer_keys"]}
                self.assertTrue(set(case["answer_types"]) <= provided_keys)

    def test_plan_rejects_cycles_reserved_ids_and_invalid_conditions(self):
        for step in (
                plan_step(deps=["read"]), plan_step("final"), plan_step("planner"),
                plan_step(when={"step": "missing", "key": "x", "equals": True}),
                dict(plan_step(), answer_keys=["x", "x"])):
            with self.subTest(step=step), self.assertRaises(ValueError):
                validate_plan({"steps": [step]}, 8)
        with self.assertRaises(ValueError):
            validate_plan({"steps": [], "answer": 42}, 8)
        with self.assertRaises(ValueError):
            validate_plan({"steps": [plan_step()]}, 0)

    @patch("lab.orchestration.external_plan", new=lambda *args: {"steps": [plan_step()]})
    def test_external_supports_all_four_executors_with_global_evidence(self):
        for variant in VARIANTS:
            traced = variant in ("claims", "validated")
            calls = [
                response(name="execute_python", args={"code": "print(42)"})
                if variant == "code" else response(name="read_property", args={"key": "heatPumpPower"}),
            ]
            if traced:
                calls.append(response(name="declare_claim", args={
                    "key": "power_w", "value": 42, "evidence_steps": [1]}))
            calls.append(answer({"power_w": 42}, traced))
            if traced:
                calls.append(response(name="declare_claim", args={
                    "key": "power_w", "value": 42, "evidence_steps": [1]}))
            calls.append(answer({"power_w": 42}, traced))
            with self.subTest(variant=variant), \
                    patch("lab.agent.request", side_effect=calls) as model, \
                    patch("lab.agent.public_request", return_value={"value": 42}), \
                    patch("lab.agent.execute", return_value={"stdout": "42", "error": None}):
                result = run_orchestrated(CONFIG, "http://dt", "building.signed_snapshot",
                                          "Read power_w.", variant, 42, tolerance=1)
                self.assertEqual(result["status"], "delivered", result.get("error"))
                self.assertEqual(result["answer"]["answers"], {"power_w": 42})
                self.assertEqual(result["budget"]["model_turns"], len(calls))
                self.assertEqual([s["id"] for s in result["steps"]],
                                 list(range(1, len(result["steps"]) + 1)))
                self.assertEqual(len(result["phases"]), 2)
                final_request = model.call_args_list[-1].args[3]
                self.assertEqual([t["function"]["name"] for t in final_request["tools"]],
                                 ["declare_claim"] if traced else [])
                self.assertIn('"id": 1', final_request["messages"][1]["content"])
                self.assertEqual(len(result["claims"]), int(traced))
                phase_prompt = result["phases"][0]["agent"]["messages"][1]["content"]
                self.assertIn("BACKGROUND CONTEXT", phase_prompt)
                self.assertIn("CURRENT PHASE:", phase_prompt)
                self.assertIn("reading-only phase must not", phase_prompt)
                self.assertEqual(result["orchestration_prompt_version"], "1.0")

    def test_self_planning_is_tool_free_and_counts_towards_shared_budget(self):
        for variant in VARIANTS:
            config = copy.deepcopy(CONFIG)
            config["orchestration"]["planner"] = "self"
            traced = variant in ("claims", "validated")
            calls = [response(name="read_property", args={"key": "heatPumpPower"})]
            if variant == "code":
                calls = [response(name="execute_python", args={"code": "print(42)"})]
            if traced:
                calls += [response(name="declare_claim", args={
                    "key": "power_w", "value": 42, "evidence_steps": [1]})]
            calls += [answer({"power_w": 42}, traced)]
            if traced:
                calls += [response(name="declare_claim", args={
                    "key": "power_w", "value": 42, "evidence_steps": [1]})]
            calls += [answer({"power_w": 42}, traced)]
            with self.subTest(variant=variant), \
                    patch("lab.orchestration.request", return_value=response(
                        json.dumps({"steps": [plan_step()]}))) as planner, \
                    patch("lab.agent.request", side_effect=calls), \
                    patch("lab.agent.public_request", return_value={"value": 42}), \
                    patch("lab.agent.execute", return_value={"stdout": "42", "error": None}):
                result = run_orchestrated(config, "http://dt", "building.signed_snapshot",
                                          "Read power_w.", variant, 42, tolerance=1)
                self.assertEqual(result["status"], "delivered", result.get("error"))
                self.assertEqual(planner.call_args.args[3]["tools"], [])
                planner_messages = planner.call_args.args[3]["messages"]
                self.assertNotIn("Your final answer MUST", planner_messages[0]["content"])
                self.assertNotIn('{"answers":', planner_messages[0]["content"])
                self.assertIn("task_to_decompose", planner_messages[1]["content"])
                self.assertIn("not to your planning response", planner_messages[0]["content"])
                self.assertEqual(result["budget"]["model_turns"], 1 + len(calls))
                self.assertEqual(result["phases"][0]["id"], "planner")

    def test_false_branch_skips_action_without_fabricating_a_subtask_result(self):
        with patch("lab.agent.request", side_effect=[
                answer({"temperature_c": 21, "power_w": 2500}),
                answer({"condition_met": False, "temperature_ok": False, "power_ok": True}),
                answer({"acted": False})]), \
                patch("lab.agent.public_request") as physical:
            result = run_orchestrated(CONFIG, "http://dt", "building.conjunctive_condition",
                                      "Act only if T<20 and P<3000.", "tools", 42, tolerance=0.02)
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(result["outcomes"]["act"]["state"], "skipped")
        self.assertNotIn("answers", result["outcomes"]["act"])
        physical.assert_not_called()

    def test_non_boolean_condition_aborts_instead_of_truthiness(self):
        with patch("lab.agent.request", side_effect=[
                answer({"temperature_c": 21}), answer({"condition_met": "false"})]):
            result = run_orchestrated(CONFIG, "http://dt", "building.temperature_condition",
                                      "Conditional request", "tools", 42, tolerance=0.02)
        self.assertEqual(result["status"], "orchestration_error")
        self.assertIn("actual boolean", result["error"])
        self.assertEqual(len(result["phases"]), 2)

    def test_wrong_subtask_keys_stop_execution(self):
        with patch("lab.agent.request", return_value=answer({"wrong": 42})) as model:
            result = run_orchestrated(CONFIG, "http://dt", "building.signed_snapshot",
                                      "Read power", "tools", 42, tolerance=1)
        self.assertEqual(result["status"], "subtask_failed")
        self.assertEqual(model.call_count, 1)
        self.assertEqual(result["attempts"], [])

    def test_validated_block_does_not_run_dependents_or_final(self):
        with patch("lab.agent.request", side_effect=[
                answer({"power_w": 42}), answer({"power_w": 42})]) as model:
            result = run_orchestrated(CONFIG, "http://dt", "building.signed_snapshot",
                                      "Read power", "validated", 42, tolerance=1)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(model.call_count, 2)
        self.assertEqual(len(result["phases"]), 1)
        self.assertIsNone(result["delivered_answer"])

    def test_malformed_self_plan_has_no_execution_or_external_fallback(self):
        config = copy.deepcopy(CONFIG)
        config["orchestration"]["planner"] = "self"
        with patch("lab.orchestration.request", return_value=response("```json\n{}\n```")), \
                patch("lab.agent.request") as executor:
            result = run_orchestrated(config, "http://dt", "building.signed_snapshot",
                                      "Read power", "tools", 42, tolerance=1)
        executor.assert_not_called()
        self.assertEqual(result["status"], "orchestration_error")
        self.assertEqual(result["budget"]["model_turns"], 1)

    def test_aggregate_turn_budget_is_not_reset_per_subtask(self):
        config = copy.deepcopy(CONFIG)
        config["max_model_turns"] = 1
        with patch("lab.agent.request", return_value=answer({"zone_c": 21, "outside_c": 0, "power_w": 42})) as model:
            result = run_orchestrated(config, "http://dt", "building.signed_snapshot",
                                      "Read power", "tools", 42, tolerance=1)
        self.assertEqual(model.call_count, 1)
        self.assertNotEqual(result["status"], "delivered")
        self.assertEqual(result["budget"]["model_turns"], 1)
        self.assertEqual(result["attempts"], [])

    def test_budget_conservatively_reserves_tokens_and_enforces_tools(self):
        budget = Budget(CONFIG, 100)
        bounded, reserved = budget.model_config(CONFIG)
        self.assertEqual(bounded["generation"]["num_predict"], 100)
        self.assertEqual(CONFIG["generation"]["num_predict"], 2048)
        budget.settle({}, reserved)
        with self.assertRaises(RuntimeError):
            budget.model_config(CONFIG)
        budget.max_tools = 1
        budget.tool_call()
        with self.assertRaises(RuntimeError):
            budget.tool_call()
        budget.deadline = 0
        with self.assertRaises(RuntimeError):
            budget.tool_call()

    @patch("lab.orchestration.external_plan", new=lambda *args: {"steps": [plan_step()]})
    def test_subtask_completion_does_not_imply_original_task_success(self):
        with patch("lab.agent.request", side_effect=[
                answer({"power_w": 42}), answer({"power_w": 99})]):
            result = run_orchestrated(CONFIG, "http://dt", "building.signed_snapshot",
                                      "Read power", "tools", 42, tolerance=1)
        task = Task("building.signed_snapshot", "Read power", {"power_w": 42}, (), 1)
        state = {"oveTSet_activate": 0, "oveTSet_u": 295.15}
        checks, _ = assess(task, result, [], state, state)
        self.assertEqual(result["status"], "delivered")
        self.assertFalse(checks["pass"])

    def test_separate_configs_select_both_planners_and_four_executors(self):
        from lab.benchmark import build_plan
        for planner in ("external", "self"):
            experiment = load_experiment(
                ROOT / f"config/experiment-building-orchestrated-{planner}-gemma4-12b.json")
            plan = build_plan(experiment)
            self.assertEqual(plan["execution_count"], 192)
            self.assertEqual(set(plan["selection"]["variants"]), set(VARIANTS))
            self.assertTrue(all(row["architecture"] == "orchestrated" and row["planner"] == planner
                                for row in plan["schedule"]))

    def test_invalid_orchestration_config_is_rejected_offline(self):
        original = load_experiment(ROOT / "config/experiment-building-orchestrated-self-gemma4-12b.json")
        for key, value in (("planner", "oracle"), ("max_steps", True),
                           ("max_steps", 17), ("max_output_tokens", 0)):
            experiment = copy.deepcopy(original)
            experiment["runtime"]["orchestration"][key] = value
            with self.subTest(key=key, value=value), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experiment.json"
                path.write_text(json.dumps(experiment))
                with self.assertRaises(ValueError):
                    load_experiment(path)

    def test_current_model_has_three_independent_complete_experiments(self):
        from lab.benchmark import build_plan
        models = ("gemma4-12b",)
        paths = []
        for model in models:
            path = ROOT / f"config/experiment-building-{model}.json"
            direct = load_experiment(path)
            paths.append(path)
            direct_shared = {k: v for k, v in direct["runtime"].items()
                             if k not in ("architecture", "orchestration")}
            self.assertEqual(direct["runtime"]["architecture"], "direct")
            self.assertEqual(build_plan(direct)["execution_count"], 192)
            for planner in ("external", "self"):
                path = ROOT / f"config/experiment-building-orchestrated-{planner}-{model}.json"
                experiment = load_experiment(path)
                paths.append(path)
                shared = {k: v for k, v in experiment["runtime"].items()
                          if k not in ("architecture", "orchestration")}
                self.assertEqual(shared, direct_shared)
                self.assertEqual(experiment["models"], direct["models"])
                self.assertEqual(experiment["selection"], direct["selection"])
                self.assertEqual(experiment["catalogues"], direct["catalogues"])
                self.assertNotIn("extends", experiment)
                plan = build_plan(experiment)
                self.assertEqual(plan["execution_count"], 192)
                self.assertEqual(len(plan["selection"]["tasks"]), 10)
                self.assertEqual(set(plan["selection"]["variants"]), set(VARIANTS))
                self.assertTrue(all(row["planner"] == planner for row in plan["schedule"]))
        self.assertEqual(set(paths), set((ROOT / "config").glob("experiment-*.json")))

    def test_native_lmstudio_planner_and_executor_round_trip(self):
        config = copy.deepcopy(CONFIG)
        config.update(backend="lmstudio", lmstudio_url="http://unused", reasoning_effort="none")
        config["generation"].update(temperature=0)
        config["orchestration"]["planner"] = "self"
        def native(message):
            return {"choices": [{"message": message, "finish_reason": "stop"}],
                    "usage": {"completion_tokens": 10}}
        planner_reply = native({"role": "assistant", "content": json.dumps({"steps": [plan_step()]})})
        first = native({"role": "assistant", "content": "", "tool_calls": [
            {"id": "read-1", "type": "function", "function": {
                "name": "read_property", "arguments": '{"key":"heatPumpPower"}'}}]})
        final = native({"role": "assistant", "content": '{"answers":{"power_w":42}}'})
        with patch("lab.orchestration.request", return_value=planner_reply), \
                patch("lab.agent.request", side_effect=[first, final, final]) as model, \
                patch("lab.agent.public_request", return_value={"value": 42}):
            result = run_orchestrated(config, "http://dt", "building.signed_snapshot",
                                      "Read power", "tools", 42, tolerance=1)
        self.assertEqual(result["status"], "delivered", result["error"])
        sent = model.call_args_list[1].args[3]["messages"]
        self.assertEqual(sent[3]["tool_call_id"], "read-1")
        self.assertEqual(result["budget"]["model_turns"], 4)
