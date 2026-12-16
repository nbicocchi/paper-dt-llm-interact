"""Lifecycle helpers: isolated scenario, independent oracle, short-lived WLDT JVM."""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time

from .http import boptest, request
from .tasks import SOURCES

ROOT = Path(__file__).resolve().parents[1]
DT_ROOT = ROOT / "dt"
DT_JAR = DT_ROOT / "target/dt-agent-lab-0.1.0.jar"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def boptest_version(config):
    return boptest(config["boptest_url"], "GET", "/version")


def check_case(config):
    cases = boptest(config["boptest_url"], "GET", "/testcases")
    if config["case"] not in [case["testcaseid"] for case in cases]:
        raise RuntimeError("Configured BOPTEST case is unavailable")


def select_case(config):
    return boptest(config["boptest_url"], "POST", f"/testcases/{config['case']}/select")["testid"]


def stop_case(config, test_id):
    return boptest(config["boptest_url"], "PUT", f"/stop/{test_id}")


def read_state(url):
    return request(url, "GET", "/state")


def advance_trial(url, token):
    """Apply queued actions and read the audit log after advancing."""
    request(url, "POST", "/admin/advance", {}, token=token)
    return request(url, "GET", "/admin/actions", token=token)


def prepare(config, test_id):
    base = config["boptest_url"]
    initial = boptest(base, "PUT", f"/initialize/{test_id}", {
        "start_time": config["scenario_start"], "warmup_period": config["warmup_seconds"]})
    boptest(base, "PUT", f"/step/{test_id}", {"step": config["step_seconds"]})
    for _ in range(config["history_steps"]):
        initial = boptest(base, "POST", f"/advance/{test_id}", {})
    return initial


def oracle(config, test_id, start, end, points=None):
    return boptest(config["boptest_url"], "PUT", f"/results/{test_id}", {
        "point_names": points or list(SOURCES.values()) + ["oveTSet_u", "oveTSet_activate"],
        "start_time": start, "final_time": end})


@contextmanager
def twin(config, test_id, directory):
    """Admin token is generated per JVM, never included in agent context or logs."""
    token = secrets.token_urlsafe(32)
    url = f"http://127.0.0.1:{free_port()}"
    env = dict(os.environ, LAB_ADMIN_TOKEN=token, BOPTEST_TEST_ID=test_id,
               BOPTEST_URL=config["boptest_url"])
    with (directory / "wldt.log").open("w") as log:
        process = subprocess.Popen(
            ["java", "-jar", str(DT_JAR), url.rsplit(":", 1)[1]],
            env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 45
            while True:
                if process.poll() is not None:
                    raise RuntimeError("WLDT JVM exited; inspect wldt.log")
                try:
                    request(url, "GET", "/state", timeout=2)
                    break
                except (OSError, RuntimeError):
                    if time.monotonic() >= deadline:
                        raise TimeoutError("WLDT did not synchronize; inspect wldt.log")
                    time.sleep(0.1)
            yield url, token
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
