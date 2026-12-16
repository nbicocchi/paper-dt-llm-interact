"""Execute generated Python in Docker, never in the host Python interpreter.

No network, mounts, credentials or Docker socket enter the container. An RPC
transport over stdin/stdout exposes ONLY the public DT API. It is a transport,
not a DT-specific helper: generated code must construct HTTP paths and bodies.
"""
import json
import os
import selectors
import subprocess
import time
import uuid

from .http import request

MAX_OUTPUT = 32_000
_PROPERTY_PATH = "/properties/"
_PUBLIC_TOOLS = {
    "describe_dt": ("GET", "/description"),
    "read_state": ("GET", "/state"),
    "read_history": ("POST", "/history"),
    "set_temperature_setpoint": ("POST", "/actions/setTemperatureSetpoint"),
}
_PUBLIC_ROUTES = tuple(_PUBLIC_TOOLS.values())
BOOTSTRAP = r'''
import sys, json, types
_wire_out, _wire_in = sys.stdout, sys.stdin
def request(method, path, body=None):
    """Return decoded JSON from the documented DT API."""
    _wire_out.write("@@DT_RPC@@" + json.dumps(
        {"method": method, "path": path, "body": body}) + "\n")
    _wire_out.flush()
    response = json.loads(_wire_in.readline())
    if "error" in response:
        raise RuntimeError(response["error"])
    return response["result"]
client = types.ModuleType("dt_http")
client.request = request
sys.modules["dt_http"] = client
'''


def public_request(base, method, path, body=None, *, timeout=10):
    """Whitelist transport access; admin endpoints and other hosts are excluded."""
    permitted = (
        (method, path) in _PUBLIC_ROUTES
        or method == "GET" and path.startswith(_PROPERTY_PATH)
        and path[len(_PROPERTY_PATH):].isalnum()
    )
    if not permitted:
        raise ValueError("Only documented public DT endpoints are available")
    return request(base, method, path, body, timeout=timeout)


def run_dt_tool(base, name, args):
    """Translate a typed DT tool into an allowed public request."""
    if name == "read_property":
        return public_request(base, "GET", _PROPERTY_PATH + args["key"])

    method, path = _PUBLIC_TOOLS[name]
    if method == "GET":
        return public_request(base, method, path)
    return public_request(base, method, path, args)


def execute(code, base, config, *, timeout=None):
    """Return stdout, errors and HTTP evidence from one disposable container."""
    if not isinstance(code, str) or len(code) > 30_000:
        raise ValueError("code must be a string <= 30000 characters")
    name = "dt-lab-code-" + uuid.uuid4().hex
    command = [
        "docker", "run", "--rm", "--name", name, "--pull=never",
        "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=32",
        "--memory=256m", "--cpus=1", "--user=65534:65534",
        "--tmpfs=/tmp:rw,noexec,nosuid,size=16m", "-i",
        config["sandbox_image"], "python", "-u", "-c",
        BOOTSTRAP + "\nexec(" + repr(code) + ", {'__name__': '__main__'})",
    ]
    limit = min(config["sandbox_timeout_seconds"], timeout or float("inf"))
    deadline = time.monotonic() + limit
    output, evidence = [], []
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    error = None
    buffer = b""
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Code sandbox time limit exceeded")
            events = selector.select(min(remaining, 1))
            if not events:
                if process.poll() is not None:
                    break
                continue
            chunk = os.read(process.stdout.fileno(), 4096)
            if not chunk:
                if buffer:
                    output.append(buffer.decode(errors="replace"))
                break
            buffer += chunk
            if len(buffer) > MAX_OUTPUT:
                raise RuntimeError("Code line/output limit exceeded")
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                line = line.decode(errors="replace")
                if line.startswith("@@DT_RPC@@"):
                    call = json.loads(line[len("@@DT_RPC@@"):])
                    if len(evidence) >= 24:
                        evidence.append({"request": call, "response": {"error": "Code HTTP call limit exceeded"}})
                        raise RuntimeError("Code HTTP call limit exceeded")
                    try:
                        result = public_request(base, call["method"], call["path"],
                                                call.get("body"), timeout=min(10, remaining))
                        response = {"result": result}
                    except Exception as exc:
                        response = {"error": str(exc)}
                    evidence.append({"request": call, "response": response})
                    process.stdin.write((json.dumps(response) + "\n").encode())
                    process.stdin.flush()
                else:
                    output.append(line + "\n")
                    if sum(map(len, output)) > MAX_OUTPUT:
                        raise RuntimeError("Code output limit exceeded")
        process.wait(timeout=max(0.1, deadline - time.monotonic()))
        if process.returncode:
            error = f"Python/container exited with status {process.returncode}"
    except Exception as exc:
        error = str(exc)
    finally:
        selector.close()
        # Remove precisely this run's container, including after timeouts.
        subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=10)
        if process.poll() is None:
            process.kill()
        process.wait()
        process.stdin.close()
        process.stdout.close()
    return {"stdout": "".join(output)[:MAX_OUTPUT], "error": error,
            "http_calls": evidence}
