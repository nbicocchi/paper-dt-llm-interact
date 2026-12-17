"""One strict JSON/parser policy for the agent, gate and offline evaluator."""
import json
import math

from .validation import valid_scalar


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"Non-standard JSON constant: {value}")


def _finite_float(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"Non-finite JSON number: {token}")
    return value


DECODER = json.JSONDecoder(object_pairs_hook=_unique_keys, parse_constant=_reject_constant,
                          parse_float=_finite_float)


def answer_shape(value):
    return (isinstance(value, dict) and isinstance(value.get("answers"), dict)
            and bool(value["answers"])
            and all(valid_scalar(item) for item in value["answers"].values()))


def parse_answer(content):
    """No fences/prose, duplicate-key resolution, coercion or inferred fields."""
    try:
        answer = DECODER.decode(content)
    except (ValueError, TypeError):
        return None
    return answer if answer_shape(answer) else None
