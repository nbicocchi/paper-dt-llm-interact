"""Structural validation only: an existing citation does NOT prove a value true."""
import math
from ..tasks.model import same_value, tolerance_for


def valid_scalar(value):
    if isinstance(value, (str, bool)):
        return True
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def validate(answer, claims, steps, tolerance):
    issues = []
    if not isinstance(answer, dict) or not isinstance(answer.get("answers"), dict):
        return ["Final answer must contain an 'answers' object"]
    answers = answer["answers"]
    if not answers:
        issues.append("answers must not be empty")
    if not all(valid_scalar(value) for value in answers.values()):
        issues.append("answers values must be finite JSON scalars")
    by_key = {claim["key"]: claim for claim in claims}
    if len(by_key) != len(claims):
        issues.append("Duplicate claim keys")
    cited = answer.get("claim_keys")
    if not isinstance(cited, list) or not all(isinstance(k, str) for k in cited):
        issues.append("claim_keys must be a list of strings")
        cited = []
    evidence = {step["id"] for step in steps
                if step["tool"] != "declare_claim" and not step["output"].get("error")}
    for key, value in answers.items():
        claim = by_key.get(key)
        if not claim:
            issues.append(f"Answer {key} has no declared claim")
        elif (not valid_scalar(claim["value"]) or not valid_scalar(value)
               or not same_value(value, claim["value"], tolerance_for(tolerance, key))):
            issues.append(f"Answer {key} differs from its declared claim")
        if key not in cited:
            issues.append(f"Answer {key} is not cited")
    for key in cited:
        if key not in by_key:
            issues.append(f"Citation {key} has no claim")
    for claim in claims:
        refs = claim.get("evidence_steps")
        if (not isinstance(refs, list) or not refs or
                any(type(ref) is not int or ref not in evidence for ref in refs)):
            issues.append(f"Claim {claim['key']} lacks valid evidence step references")
    return issues
