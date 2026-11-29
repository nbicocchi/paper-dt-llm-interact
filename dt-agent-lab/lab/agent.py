"""One tool-calling loop; variants differ only in available support."""
import json
import time

from .http import request
from .sandbox import execute, public_request
from .validation import validate, valid_scalar
from .backends import lmstudio_chat
from .response import DECODER, parse_answer

VARIANTS = ("code", "tools", "claims", "validated")
API_GUIDE = """
You operate building-1, a BOPTEST building represented by a WLDT Digital Twin.
You may act ONLY when the user explicitly requests an action.
The simulation clock is frozen while you answer. Actions queue for the next step;
report a queued command, never pretend a room instantly reaches its setpoint.
Public DT HTTP API (JSON):
GET /description: property keys, units, action description.
GET /state: {"id":"building-1","properties":{key:{"value":number,"unit":str,"simulationTime":seconds}}}
GET /properties/{key}: {"value":number,"unit":str,"simulationTime":seconds}
POST /history {"property":key,"start":seconds,"end":seconds}:
  {"property":key,"unit":str,"time":[...],"values":[...]} (inclusive endpoints).
POST /actions/setTemperatureSetpoint {"value":number}: queues a 5..35 Celsius
  setpoint and returns {"action":...,"value":...,"status":"pending",...}.
Properties: zoneTemperature, outsideTemperature, supplyTemperature,
returnTemperature, setpoint (all Celsius); co2 (ppm); heatPumpPower (W);
cop (dimensionless); simulationTime (seconds). History windows <= 86400 seconds.
For generated Python use:
  from dt_http import request
  data = request("GET", "/properties/zoneTemperature")
  print(data)
This generic HTTP transport is the only network access. Python standard library
is available. Each execution is isolated; no variables persist. Print results.
Your final answer MUST be a JSON object, without markdown fences:
{"answers":{"requested_key":value},"text":"brief explanation"}
Use the exact answer keys requested by the user. Values must be JSON scalars.
Read observations through tools; do not guess. Do not include extra answer keys.
"""
CLAIM_GUIDE = """
Additionally, declare each final factual answer through declare_claim after
gathering evidence. The claim key must equal the answer key. Tool outputs include
step_id: cite the producing step numbers in evidence_steps, never claim steps.
Also include "claim_keys":["requested_key",...] in the final JSON.
Preserve JSON types: a numerical claim value must be a number, not a quoted string.
For example, declare value 18.5, not "18.5". Re-declaring a key revises its claim.
A citation establishes provenance, not semantic correctness.
"""


def tool(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": required, "additionalProperties": False}}}


def definitions(variant):
    tools = [tool("execute_python", "Run Python in an isolated sandbox. Print your results.",
                  {"code": {"type": "string"}}, ["code"])]
    if variant != "code":
        tools += [
            tool("describe_dt", "Read the DT capabilities.", {}, []),
            tool("read_state", "Read all current DT properties.", {}, []),
            tool("read_property", "Read a property, unit and simulation timestamp.",
                 {"key": {"type": "string"}}, ["key"]),
            tool("read_history", "Read inclusive sample history for one property.",
                 {"property": {"type": "string"}, "start": {"type": "number"},
                  "end": {"type": "number"}}, ["property", "start", "end"]),
            tool("set_temperature_setpoint", "Queue an explicitly requested setpoint, in Celsius.",
                 {"value": {"type": "number", "minimum": 5, "maximum": 35}}, ["value"]),
        ]
    if variant in ("claims", "validated"):
        tools.append(tool("declare_claim", "Declare a factual value with supporting tool step IDs.",
                          {"key": {"type": "string"},
                           "value": {"type": ["number", "boolean", "string"],
                                     "description": "Preserve the answer's JSON type; numbers must not be quoted."},
                           "evidence_steps": {"type": "array", "items": {"type": "integer"}}},
                          ["key", "value", "evidence_steps"]))
    return tools


def run_agent(config, dt_url, prompt, variant, seed, *, tolerance, progress=None,
              evidence_steps=None, budget=None, allowed_tools=None):
    if variant not in VARIANTS:
        raise ValueError(variant)
    system = API_GUIDE + (CLAIM_GUIDE if variant in ("claims", "validated") else "")
    if variant in ("claims", "validated"):
        system += (f"\nAbsolute numeric answer/claim tolerances: {json.dumps(tolerance)}. "
                   "For a per-key map, __default__ applies to other intermediate keys. "
                   "Boolean and string values must match exactly.\n")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    tools = definitions(variant)
    if allowed_tools is not None:
        tools = [entry for entry in tools if entry["function"]["name"] in allowed_tools]
    allowed = {entry["function"]["name"] for entry in tools}
    steps, claims, attempts, generations = list(evidence_steps or []), [], [], []
    start = time.monotonic()
    deadline = start + config["task_timeout_seconds"]
    if budget is not None:
        deadline = min(deadline, budget.deadline)
    retry_count = 0
    answer = None
    status = "turn_limit"
    error = None
    seen = {}
    def checkpoint():
        if progress is not None:
            progress({"messages": messages, "steps": steps, "claims": claims,
                      "attempts": attempts, "generations": generations})

    try:
        checkpoint()
        for _ in range(config["max_model_turns"]):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Task time limit exceeded")
            timeout = min(config["request_timeout_seconds"], remaining)
            call_config = config
            if budget is not None:
                call_config, reserved = budget.model_config(config)
            if config.get("backend", "ollama") == "lmstudio":
                response = lmstudio_chat(call_config, messages, tools, seed, timeout,
                                         transport=request)
            elif config.get("backend", "ollama") == "ollama":
                options = dict(call_config["generation"], seed=seed)
                response = request(config["ollama_url"], "POST", "/api/chat", {
                    "model": config["model"], "messages": messages, "tools": tools,
                    "stream": False, "think": config["thinking"], "options": options,
                }, timeout=timeout)
            else:
                raise ValueError("Unknown backend")
            if budget is not None:
                budget.settle(response, reserved)
            message = response["message"]
            generations.append({key: value for key, value in response.items() if key != "message"})
            messages.append(message)
            checkpoint()
            calls = message.get("tool_calls") or []
            if calls:
                for call in calls:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Task time limit exceeded")
                    if len(steps) >= config["max_tool_calls"]:
                        raise RuntimeError("Tool call limit exceeded")
                    if budget is not None:
                        budget.tool_call()
                    name = call["function"]["name"]
                    args = call["function"]["arguments"]
                    if isinstance(args, str):
                        args = DECODER.decode(args)
                    signature = json.dumps([name, args], sort_keys=True)
                    seen[signature] = seen.get(signature, 0) + 1
                    step_id = len(steps) + 1
                    before = time.monotonic()
                    try:
                        if name not in allowed:
                            raise ValueError("Unknown or disabled tool")
                        if seen[signature] > 3:
                            raise RuntimeError("Repeated identical tool call")
                        if name == "execute_python":
                            result = execute(args["code"], dt_url, config,
                                             timeout=deadline - time.monotonic())
                        elif name == "describe_dt":
                            result = public_request(dt_url, "GET", "/description")
                        elif name == "read_state":
                            result = public_request(dt_url, "GET", "/state")
                        elif name == "read_property":
                            result = public_request(dt_url, "GET", "/properties/" + args["key"])
                        elif name == "read_history":
                            result = public_request(dt_url, "POST", "/history", args)
                        elif name == "set_temperature_setpoint":
                            result = public_request(dt_url, "POST", "/actions/setTemperatureSetpoint", args)
                        else:
                            if not isinstance(args["key"], str) or not valid_scalar(args["value"]):
                                raise ValueError("Claim must have a string key and finite scalar value")
                            refs = args["evidence_steps"]
                            if not isinstance(refs, list):
                                raise ValueError("evidence_steps must be a list")
                            claim = {"key": args["key"], "value": args["value"], "evidence_steps": refs}
                            # A retry can revise a claim. The trace still retains
                            # every declaration; validation uses the latest value.
                            claims[:] = [item for item in claims if item["key"] != claim["key"]]
                            claims.append(claim)
                            result = {"declared": args["key"]}
                        output = result if isinstance(result, dict) else {"result": result}
                    except Exception as exc:
                        output = {"error": str(exc)}
                    steps.append({"id": step_id, "tool": name, "input": args, "output": output,
                                  "seconds": time.monotonic() - before})
                    tool_message = {"role": "tool", "tool_name": name,
                                    "content": json.dumps({"step_id": step_id, **output})}
                    if config.get("backend") == "lmstudio":
                        tool_message["tool_call_id"] = call["id"]
                    messages.append(tool_message)
                    checkpoint()
                continue
            answer = parse_answer(message.get("content", ""))
            issues = validate(answer, claims, steps, tolerance) if variant in ("claims", "validated") else []
            attempts.append({"answer": answer, "raw": message.get("content", ""), "issues": issues})
            checkpoint()
            if variant == "validated" and issues:
                if retry_count < config["validation_retries"]:
                    retry_count += 1
                    messages.append({"role": "user", "content":
                                     "Deterministic structural validation failed: " + json.dumps(issues)
                                     + ". Repair claims/references/final JSON. Do not repeat physical actions."})
                    checkpoint()
                    continue
                status = "blocked"
            else:
                status = "delivered" if answer is not None else "invalid_format"
            break
    except Exception as exc:
        status, error = "runtime_error", str(exc)
    issues = validate(answer, claims, steps, tolerance) if variant in ("claims", "validated") else []
    return {"variant": variant, "status": status, "answer": answer,
            "delivered_answer": answer if status == "delivered" else None,
            "claims": claims, "structural_issues": issues, "steps": steps,
            "attempts": attempts, "retries": retry_count, "messages": messages,
            "generations": generations, "error": error, "seconds": time.monotonic() - start}
