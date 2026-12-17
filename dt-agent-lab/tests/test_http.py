"""HTTPX transport contracts, without external services."""
from http import HTTPStatus
import json
import unittest
from unittest.mock import patch

import httpx

from lab.adapters.http import boptest, request

_BASE = "http://dt.test"


class HTTPTests(unittest.TestCase):
    def _request(self, handler, *args, **kwargs):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch("lab.adapters.http.httpx.Client", return_value=client) as factory:
            result = request(_BASE, *args, **kwargs)
        self.assertFalse(factory.call_args.kwargs["follow_redirects"])
        self.assertIsInstance(factory.call_args.kwargs["timeout"], httpx.Timeout)
        return result

    def test_json_and_auth(self):
        def handler(req):
            self.assertEqual(req.method, "POST")
            self.assertEqual(str(req.url), _BASE + "/actions/setTemperatureSetpoint")
            self.assertEqual(req.headers["Authorization"], "Bearer secret")
            self.assertEqual(req.headers["Content-Type"], "application/json")
            self.assertEqual(json.loads(req.content), {"value": 21.5})
            return httpx.Response(HTTPStatus.OK, json={"status": "pending"})

        result = self._request(handler, "POST", "/actions/setTemperatureSetpoint",
                               {"value": 21.5}, token="secret", timeout=5)
        self.assertEqual(result, {"status": "pending"})

    def test_empty_post_and_get(self):
        for method, content in (("GET", b""), ("POST", b"{}"), ("PUT", b"{}")):
            with self.subTest(method=method):
                def handler(req):
                    self.assertEqual(req.content, content)
                    self.assertNotIn("Authorization", req.headers)
                    return httpx.Response(HTTPStatus.OK, json={})

                self.assertEqual(self._request(handler, method, "/state"), {})

    def test_empty_and_plain_responses(self):
        for body, expected in (("", None), ("OK", "OK"), ('{"value":18}', {"value": 18})):
            with self.subTest(body=body):
                self.assertEqual(self._request(
                    lambda req: httpx.Response(HTTPStatus.OK, text=body),
                    "GET", "/state"), expected)

    def test_http_error_is_bounded(self):
        with self.assertRaises(RuntimeError) as raised:
            self._request(lambda req: httpx.Response(
                HTTPStatus.BAD_REQUEST, text="x" * 3000), "POST", "/action", {})
        self.assertIn("POST /action: HTTP 400:", str(raised.exception))
        self.assertLess(len(str(raised.exception)), 2100)

    def test_redirect_is_not_followed(self):
        calls = []

        def handler(req):
            calls.append(req)
            return httpx.Response(HTTPStatus.TEMPORARY_REDIRECT,
                                  headers={"Location": "http://other.test/action"})

        with self.assertRaisesRegex(RuntimeError, "HTTP 307"):
            self._request(handler, "POST", "/action", {"value": 22}, token="secret")
        self.assertEqual(len(calls), 1)

    def test_network_no_retry(self):
        calls = []

        def handler(req):
            calls.append(req)
            raise httpx.ReadTimeout("timeout", request=req)

        with self.assertRaises(httpx.ReadTimeout):
            self._request(handler, "POST", "/action", {"value": 22})
        self.assertEqual(len(calls), 1)

    def test_retries_disabled(self):
        client = httpx.Client(transport=httpx.MockTransport(
            lambda req: httpx.Response(HTTPStatus.OK, json={})))
        with patch("lab.adapters.http.httpx.HTTPTransport") as transport, \
                patch("lab.adapters.http.httpx.Client", return_value=client):
            request(_BASE, "GET", "/state")
        transport.assert_called_once_with(retries=0)

    def test_nonfinite_body_rejected(self):
        with patch("lab.adapters.http.httpx.Client") as client:
            with self.assertRaises(ValueError):
                request(_BASE, "POST", "/action", {"value": float("nan")})
        client.assert_not_called()

    def test_boptest_payloads(self):
        with patch("lab.adapters.http.request", return_value={
                "status": HTTPStatus.OK, "payload": {"time": 300}}):
            self.assertEqual(boptest(_BASE, "GET", "/version"), {"time": 300})
        with patch("lab.adapters.http.request", return_value={
                "status": HTTPStatus.BAD_REQUEST, "payload": "invalid"}):
            with self.assertRaisesRegex(RuntimeError, "BOPTEST"):
                boptest(_BASE, "GET", "/version")
