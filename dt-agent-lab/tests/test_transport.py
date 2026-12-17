import unittest
from unittest.mock import patch

from lab.adapters.sandbox import public_request


class TransportTests(unittest.TestCase):
    def test_admin_and_arbitrary_hosts_are_not_exposed(self):
        for method, path in [
            ("POST", "/admin/advance"), ("GET", "/admin/actions"),
            ("GET", "http://localhost:8000/testcases"),
            ("GET", "/properties/../admin/actions"), ("DELETE", "/state"),
        ]:
            with self.assertRaises(ValueError):
                public_request("http://unused", method, path)

    @patch("lab.adapters.sandbox.request")
    def test_documented_api_is_allowed(self, request):
        public_request("http://unused", "GET", "/properties/zoneTemperature")
        request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
