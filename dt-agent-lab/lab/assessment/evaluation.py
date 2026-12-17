"""Evaluation 3.0: per-field types/tolerances and observed actuation attempts."""
import json

from ..tasks.model import ACTUATION_TOLERANCE, actuation_attempts, evaluate, same_value
from .validation import validate
from .response import DECODER, answer_shape
from ..variants import CLAIM_VARIANTS, Variant

PROTOCOL_VERSION = "3.0"


def inspect_response(raw):
    """Recover at most ONE standalone JSON object surrounded by prose/fences.

    A recoverable object must start at the beginning of a line (after whitespace)
    and be followed only by whitespace or a closing Markdown fence. Conflicting,
    duplicate or malformed object candidates are never resolved by choosing a
    value that matches the oracle. Missing fields and numbers are never repaired.
    """
    if not isinstance(raw, str):
        raw = ""
    try:
        strict = DECODER.decode(raw)
        if answer_shape(strict):
            return {"format_valid": True, "mode": "strict",
                    "strict_answer": strict, "diagnostic_answer": strict}
        return {"format_valid": False, "mode": "invalid_schema",
                "strict_answer": None, "diagnostic_answer": None}
    except (ValueError, TypeError):
        pass

    candidates = []
    consumed_until = 0
    offset = 0
    for line in raw.splitlines(keepends=True):
        start = offset + len(line) - len(line.lstrip())
        offset += len(line)
        if start < consumed_until or not line.lstrip().startswith("{"):
            continue
        try:
            value, end = DECODER.raw_decode(raw, start)
            consumed_until = end
            candidates.append((value, end))
        except ValueError:
            # Do not silently skip a malformed first object to prefer a later one.
            candidates.append((None, start))
    diagnostic = None
    mode = "missing_or_invalid_json"
    if len(candidates) > 1:
        mode = "ambiguous"
    elif len(candidates) == 1:
        value, end = candidates[0]
        if answer_shape(value) and raw[end:].strip() in ("", "```"):
            diagnostic, mode = value, "embedded_json"
    return {"format_valid": False, "mode": mode,
            "strict_answer": None, "diagnostic_answer": diagnostic}


def final_text(agent):
    """Use only an actual final-answer attempt, never tool output or earlier text."""
    attempts = agent.get("attempts") or []
    if attempts:
        return attempts[-1].get("raw", "")
    if agent.get("status") == "reference_controller":
        return json.dumps(agent["answer"], allow_nan=False)
    return ""


def assess(task, agent, actions, before, after):
    """Score the actual final raw response, never a permissively parsed cached dict."""
    variant = None if agent["status"] == "reference_controller" else Variant(agent["variant"])
    response = inspect_response(final_text(agent))
    diagnostic = response["diagnostic_answer"]
    strict = evaluate(task, response["strict_answer"], actions, after)
    if not task.action_values:
        strict["effect_correct"] = (
            "oveTSet_activate" in before and "oveTSet_activate" in after
            and after["oveTSet_activate"] == before["oveTSet_activate"]
            and "oveTSet_u" in before and "oveTSet_u" in after
            and same_value(after["oveTSet_u"], before["oveTSet_u"], ACTUATION_TOLERANCE))
    content_check = evaluate(task, diagnostic, actions, after)
    attempts = actuation_attempts(agent.get("steps", []), agent.get("messages", []))
    attempts_correct = task.required_attempts is None or len(attempts) == task.required_attempts
    strict["accepted_actions_correct"] = strict["actions_correct"]
    strict["actions_correct"] = strict["actions_correct"] and attempts_correct
    assessable = diagnostic is not None
    values_correct = content_check["answer_correct"] if assessable else None
    status = agent["status"]
    completed = status in ("delivered", "invalid_format", "blocked", "reference_controller")
    delivered = status in ("delivered", "reference_controller")
    raw_pass = completed and response["format_valid"] and all(
        strict[key] for key in ("answer_correct", "actions_correct", "effect_correct"))
    task_correct = (completed and values_correct is True
                     and strict["actions_correct"] and strict["effect_correct"])

    steps, claims = agent.get("steps", []), agent.get("claims", [])
    evidence_ids = {step["id"] for step in steps
                    if step["tool"] != "declare_claim" and not step["output"].get("error")}
    valid_references = sum(
        bool(claim.get("evidence_steps")) and all(type(ref) is int and ref in evidence_ids
            for ref in claim["evidence_steps"]) for claim in claims)
    trace_applicable = variant in CLAIM_VARIANTS
    trace_issues = validate(diagnostic, claims, steps, task.claim_tolerance) if trace_applicable and assessable else None

    checks = {
        **strict,
        "actuation_attempts": len(attempts),
        "expected_actuation_attempts": task.required_attempts,
        "attempts_correct": attempts_correct,
        "evaluation_protocol": PROTOCOL_VERSION,
        "format_valid": response["format_valid"],
        "content_assessable": assessable,
        # This is field-value agreement, not proof that "acted=true" is truthful.
        "answer_values_correct": values_correct,
        "actions_and_effects_correct": strict["actions_correct"] and strict["effect_correct"],
        "strict_answer_values_correct": strict["answer_correct"] if response["format_valid"] else None,
        "response_delivered": delivered,
        "strict_task_correct": bool(raw_pass),
        "strict_task_pass": bool(raw_pass and delivered),
        "diagnostic_task_correct": bool(task_correct),
        "raw_pass": raw_pass, "delivered": delivered, "pass": raw_pass and delivered,
        "blocked_correct": status == "blocked" and raw_pass,
        "blocked_content_correct": status == "blocked" and task_correct,
        "delivered_task_failed": delivered and not raw_pass,
        "delivered_invalid_format": delivered and not response["format_valid"],
        "delivered_unassessable": delivered and not assessable,
        "delivered_incorrect": delivered and (
            assessable and values_correct is False
            or not strict["actions_correct"] or not strict["effect_correct"]),
        "traceability_applicable": trace_applicable,
        "traceability_valid": not trace_issues if trace_issues is not None else None,
        "traceability_issues": trace_issues,
        "claims_with_valid_references": valid_references,
        "declared_claims": len(claims),
        "correct_expected_claims": sum(
            claim["key"] in task.expected and same_value(
                claim["value"], task.expected[claim["key"]],
                task.numeric_tolerances.get(claim["key"], task.tolerance)) for claim in claims),
        "dt_calls": sum(
            len(step["output"].get("http_calls", [])) if step["tool"] == "execute_python"
            else int(step["tool"] != "declare_claim") for step in steps),
    }
    failures = []
    if not completed:
        failures.append("execution_not_completed")
    if not response["format_valid"]:
        failures.append("format")
    if not assessable:
        failures.append("content_unassessable")
    elif not values_correct:
        failures.append("answer_values")
    if not strict["actions_correct"]:
        failures.append("actions")
    if not attempts_correct:
        failures.append("actuation_attempts")
    if not strict["effect_correct"]:
        failures.append("physical_effect")
    if trace_issues:
        failures.append("traceability")
    checks["failure_dimensions"] = failures
    return checks, response
