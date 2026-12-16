"""JSON transport; unwrap BOPTEST payloads separately from DT and model APIs."""
import json
from http import HTTPStatus
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def request(base, method, path, body=None, *, timeout=180, token=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None or method in ("POST", "PUT"):
        data = json.dumps({} if body is None else body, allow_nan=False).encode()
        headers["Content-Type"] = "application/json"
    else:
        data = None
    try:
        with urlopen(Request(base + path, data=data, headers=headers, method=method),
                     timeout=timeout) as response:
            raw = response.read().decode()
    except HTTPError as error:
        raise RuntimeError(f"{method} {path}: HTTP {error.code}: "
                           f"{error.read().decode()[:2000]}") from error
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw  # BOPTEST /stop returns plain text.


def boptest(base, method, path, body=None):
    result = request(base, method, path, body)
    if isinstance(result, dict) and "status" in result:
        if result["status"] != HTTPStatus.OK:
            raise RuntimeError(f"BOPTEST {path}: {result}")
        return result["payload"]
    return result
