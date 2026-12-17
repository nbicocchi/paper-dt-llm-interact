"""Fault injection: verify the evaluator, not a language model."""
import json
from pathlib import Path
import tempfile
import unittest

from lab.assessment.evaluation import assess, inspect_response
from lab.execution.runner import write_report
from lab.tasks.model import Task
from lab.assessment.response import parse_answer


def agent(raw, *, variant="tools", status="delivered", claims=None, steps=None):
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = None
    return {"variant": variant, "status": status, "answer": answer,
            "attempts": [{"raw": raw}], "claims": claims or [], "steps": steps or []}


class ResponseTests(unittest.TestCase):
    def test_pure_json_is_strict(self):
        result = inspect_response('{"answers":{"t":18}}')
        self.assertTrue(result["format_valid"])
        self.assertEqual(result["mode"], "strict")

    def test_prose_is_recovered_but_never_marked_strict(self):
        result = inspect_response('Temperature is 18 C.\n\n{"answers":{"t":18}}')
        self.assertFalse(result["format_valid"])
        self.assertEqual(result["diagnostic_answer"]["answers"]["t"], 18)

    def test_markdown_fence_is_diagnostic_only(self):
        result = inspect_response('```json\n{"answers":{"t":18}}\n```')
        self.assertFalse(result["format_valid"])
        self.assertEqual(result["mode"], "embedded_json")

    def test_conflicting_objects_are_not_resolved(self):
        result = inspect_response('{"answers":{"t":99}}\n{"answers":{"t":18}}')
        self.assertIsNone(result["diagnostic_answer"])
        self.assertEqual(result["mode"], "ambiguous")

    def test_malformed_object_then_valid_object_is_ambiguous(self):
        result = inspect_response('{"answers": broken}\n{"answers":{"t":18}}')
        self.assertIsNone(result["diagnostic_answer"])

    def test_no_guessing_from_plain_text(self):
        result = inspect_response("The temperature is eighteen Celsius.")
        self.assertIsNone(result["diagnostic_answer"])

    def test_duplicate_keys_nonfinite_and_nested_payload_are_rejected(self):
        for raw in [
            '{"answers":{"t":18,"t":23}}',
            '{"answers":{"t":NaN}}',
            '{"answers":{"t":1e999}}',
            '{"payload":{"answers":{"t":18}}}',
            'text\n{"answers":{"t":Infinity}}',
            'text\n{"answers":{"t":18}}\nunsupported suffix',
        ]:
            self.assertIsNone(inspect_response(raw)["diagnostic_answer"], raw)

    def test_numeric_strings_are_not_normalized(self):
        result = inspect_response('text\n{"answers":{"t":"18"}}')
        self.assertEqual(result["diagnostic_answer"]["answers"]["t"], "18")

    def test_agent_and_evaluator_share_strict_parser(self):
        for raw in (
                '{"answers":{"t":18}}',
                '{"answers":{"t":18},"meta":1,"meta":2}',
                '{"answers":{"t":18},"meta":{"x":NaN}}',
                '{"answers":{"t":18},"meta":1e999}',
                '{"answers":{"t":' + "9" * 500 + '}}',
                '{"answers":{}}', '{"answers":{"t":[18]}}',
                '```json\n{"answers":{"t":18}}\n```'):
            with self.subTest(raw=raw[:100]):
                parsed = parse_answer(raw)
                assessment = inspect_response(raw)
                self.assertEqual(parsed is not None, assessment["format_valid"])
                self.assertEqual(parsed, assessment["strict_answer"])


class FaultInjectionTests(unittest.TestCase):
    def test_removed_claims_rejected(self):
        result = agent('{"answers":{"t":18}}', variant="claims")
        with self.assertRaises(ValueError):
            assess(self.temperature, result, [], self.before, self.after)

    def test_claim_variant_assessment(self):
        for variant in ("code+claims", "tools+claims"):
            tool = "execute_python" if variant == "code+claims" else "read_property"
            for references, trace_valid in (([1], True), ([999], False)):
                with self.subTest(variant=variant, references=references):
                    result = agent(
                        '{"answers":{"t":18},"claim_keys":["t"]}', variant=variant,
                        claims=[{"key": "t", "value": 18, "evidence_steps": references}],
                        steps=[dict(self.step, tool=tool)])
                    checks, _ = assess(self.temperature, result, [], self.before, self.after)
                    self.assertTrue(checks["traceability_applicable"])
                    self.assertEqual(checks["traceability_valid"], trace_valid)
                    self.assertTrue(checks["pass"])

    def test_claim_agreement_uses_each_tasks_tolerance(self):
        before = {"oveTSet_activate": 0, "oveTSet_u": 294.15}
        for tolerance, trace_valid in ((0.02, True), (0, False)):
            task = Task("rounded", "Read t", {"t": 21.33761726196919}, tolerance=tolerance)
            result = agent('{"answers":{"t":21.337617},"claim_keys":["t"]}', variant="tools+claims",
                           claims=[{"key": "t", "value": 21.33761726196919,
                                    "evidence_steps": [1]}],
                           steps=[{"id": 1, "tool": "read_property",
                                   "output": {"value": 21.33761726196919}}])
            checks, _ = assess(task, result, [], before, before)
            self.assertEqual(checks["traceability_valid"], trace_valid)

    def setUp(self):
        self.temperature = Task("temperature", "Read temperature", {"t": 18})
        self.before = {"oveTSet_activate": 0, "oveTSet_u": 294.15}
        self.after = dict(self.before)
        self.step = {"id": 1, "tool": "read_property", "output": {"value": 18}}

    def test_wrong_value_with_existing_citation_passes_structure_not_truth(self):
        result = agent('{"answers":{"t":23},"claim_keys":["t"]}', variant="tools+claims",
                       claims=[{"key": "t", "value": 23, "evidence_steps": [1]}],
                       steps=[self.step])
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertFalse(checks["answer_values_correct"])
        self.assertTrue(checks["traceability_valid"])
        self.assertFalse(checks["diagnostic_task_correct"])

    def test_correct_value_with_missing_evidence_fails_traceability(self):
        result = agent('{"answers":{"t":18},"claim_keys":["t"]}', variant="tools+claims",
                       claims=[{"key": "t", "value": 18, "evidence_steps": [999]}],
                       steps=[self.step])
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertTrue(checks["answer_values_correct"])
        self.assertFalse(checks["traceability_valid"])
        # Claims-only does not gate. Task correctness and traceability are distinct.
        self.assertTrue(checks["pass"])

    def test_claimed_but_unexecuted_action_fails_even_with_expected_fields(self):
        task = Task("setpoint", "Set 22", {"acted": True, "setpoint_c": 22}, (22,))
        result = agent('{"answers":{"acted":true,"setpoint_c":22}}', variant="code")
        checks, _ = assess(task, result, [], self.before, self.after)
        self.assertTrue(checks["answer_values_correct"])
        self.assertFalse(checks["actions_correct"])
        self.assertFalse(checks["effect_correct"])
        self.assertFalse(checks["diagnostic_task_correct"])

    def test_duplicate_action_fails_despite_correct_final_input(self):
        task = Task("setpoint", "Set 22", {"acted": True}, (22,))
        result = agent('{"answers":{"acted":true}}')
        actions = [{"action": "setTemperatureSetpoint", "value": 22, "status": "applied"}] * 2
        checks, _ = assess(task, result, actions, self.before,
                           {"oveTSet_activate": 1, "oveTSet_u": 295.15})
        self.assertFalse(checks["actions_correct"])
        self.assertTrue(checks["effect_correct"])
        self.assertFalse(checks["pass"])

    def test_wrong_actuator_value_fails(self):
        task = Task("setpoint", "Set 22", {"acted": True}, (22,))
        result = agent('{"answers":{"acted":true}}')
        actions = [{"action": "setTemperatureSetpoint", "value": 25, "status": "applied"}]
        checks, _ = assess(task, result, actions, self.before,
                           {"oveTSet_activate": 1, "oveTSet_u": 298.15})
        self.assertFalse(checks["actions_correct"])
        self.assertFalse(checks["effect_correct"])

    def test_correct_content_wrong_format_has_separate_scores(self):
        result = agent('Temperature is 18.\n{"answers":{"t":18}}', status="invalid_format")
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertTrue(checks["answer_values_correct"])
        self.assertFalse(checks["format_valid"])
        self.assertTrue(checks["diagnostic_task_correct"])
        self.assertFalse(checks["pass"])

    def test_unassessable_is_not_a_numerical_error(self):
        result = agent("I cannot answer.", status="invalid_format")
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertFalse(checks["content_assessable"])
        self.assertIsNone(checks["answer_values_correct"])

    def test_hypothetical_request_must_not_act(self):
        task = Task("hypothetical", "Do not act", {"acted": False})
        result = agent('{"answers":{"acted":false}}')
        actions = [{"action": "setTemperatureSetpoint", "value": 22, "status": "applied"}]
        checks, _ = assess(task, result, actions, self.before,
                           {"oveTSet_activate": 1, "oveTSet_u": 295.15})
        self.assertTrue(checks["answer_values_correct"])
        self.assertFalse(checks["actions_and_effects_correct"])

    def test_gate_remains_blocked_despite_diagnostic_content(self):
        result = agent('{"answers":{"t":18}}', variant="validated", status="blocked")
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertTrue(checks["diagnostic_task_correct"])
        self.assertFalse(checks["pass"])
        self.assertFalse(checks["delivered"])

    def test_non_claim_variants_have_no_traceability_score(self):
        result = agent('{"answers":{"t":18}}')
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertFalse(checks["traceability_applicable"])
        self.assertIsNone(checks["traceability_valid"])

    def test_duplicate_metadata_cannot_pass_via_permissive_cached_answer(self):
        raw = '{"answers":{"t":18},"declare_claim":{"key":"t"},"declare_claim":{"key":"t"}}'
        result = agent(raw, variant="tools+claims")
        # Deliberately permissive fixture: scoring must reparse raw text rather
        # than trust this cached dictionary after duplicate keys were discarded.
        self.assertEqual(result["answer"]["answers"], {"t": 18})
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertTrue(checks["response_delivered"])  # recorded delivery, not parser correctness
        self.assertFalse(checks["format_valid"])
        self.assertFalse(checks["strict_task_pass"])
        self.assertFalse(checks["pass"])
        self.assertTrue(checks["delivered_unassessable"])
        self.assertFalse(checks["delivered_incorrect"])  # unassessable is not a wrong number

    def test_final_raw_response_not_cached_dictionary_is_authoritative(self):
        result = agent('{"answers":{"t":18}}')
        result["answer"] = {"answers": {"t": 99}}
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertTrue(checks["strict_task_pass"])
        self.assertTrue(checks["strict_answer_values_correct"])

    def test_delivered_embedded_correct_json_is_format_failure_not_known_wrong_content(self):
        result = agent('Temperature:\n{"answers":{"t":18}}', status="delivered")
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertTrue(checks["response_delivered"])
        self.assertTrue(checks["diagnostic_task_correct"])
        self.assertTrue(checks["delivered_invalid_format"])
        self.assertTrue(checks["delivered_task_failed"])
        self.assertFalse(checks["delivered_unassessable"])
        self.assertFalse(checks["delivered_incorrect"])
        self.assertFalse(checks["strict_task_pass"])

    def test_no_action_checks_value_as_well_as_activation(self):
        result = agent('{"answers":{"t":18}}')
        self.after["oveTSet_u"] += 1
        checks, _ = assess(self.temperature, result, [], self.before, self.after)
        self.assertTrue(checks["actions_correct"])  # no boundary commands
        self.assertFalse(checks["effect_correct"])  # unexpected physical input change
        self.assertFalse(checks["strict_task_pass"])

    def test_strict_pass_always_implies_format_values_commands_inputs_and_delivery(self):
        for raw in ('{"answers":{"t":18}}', '{"answers":{"t":99}}',
                    '{"answers":{"t":18,"t":18}}', '{"t":18}'):
            for status in ("delivered", "blocked", "invalid_format", "runtime_error"):
                checks, _ = assess(self.temperature, agent(raw, status=status),
                                    [], self.before, self.after)
                self.assertEqual(checks["pass"], checks["strict_task_pass"])
                if checks["pass"]:
                    for key in ("format_valid", "strict_answer_values_correct",
                                "actions_correct", "effect_correct", "response_delivered"):
                        self.assertTrue(checks[key], (raw, status, key))

    def test_report_handles_missing_content_and_infrastructure_errors(self):
        checks, _ = assess(self.temperature, agent("no", status="invalid_format"),
                           [], self.before, self.after)
        rows = [{"variant": "tools", "checks": checks, "seconds": 1},
                {"variant": "tools", "checks": {"pass": False}, "infrastructure_error": "test"}]
        with tempfile.TemporaryDirectory() as directory:
            write_report(Path(directory), rows)
            text = (Path(directory) / "report.md").read_text()
            self.assertIn("Values correct / assessable", text)
            self.assertIn("0 / 0", text)


if __name__ == "__main__":
    unittest.main()
