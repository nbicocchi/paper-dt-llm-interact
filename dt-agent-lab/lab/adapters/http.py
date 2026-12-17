"""JSON transport; unwrap BOPTEST payloads separately from DT and model APIs."""
import json
from http import HTTPStatus

import httpx

_DEFAULT_TIMEOUT = 180
_ERROR_BODY_LIMIT = 2000


def request(base, method, path, body=None, *, timeout=_DEFAULT_TIMEOUT, token=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None or method in ("POST", "PUT"):
        data = json.dumps({} if body is None else body, allow_nan=False).encode()
        headers["Content-Type"] = "application/json"
    else:
        data = None
    # Never replay actions or forward credentials through redirects.
    with httpx.Client(timeout=httpx.Timeout(timeout), follow_redirects=False,
                      transport=httpx.HTTPTransport(retries=0)) as client:
        response = client.request(method, base + path, content=data, headers=headers)
    if not response.is_success:
        raise RuntimeError(f"{method} {path}: HTTP {response.status_code}: "
                           f"{response.text[:_ERROR_BODY_LIMIT]}")
    raw = response.text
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
