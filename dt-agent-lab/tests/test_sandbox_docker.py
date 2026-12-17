"""Optional real-container tests: LAB_TEST_DOCKER=1 python3 -m unittest discover -s tests."""
import os
from pathlib import Path
import unittest

from lab.adapters.sandbox import execute

from lab.config.configuration import load_config

CONFIG = load_config(Path(__file__).resolve().parents[1] / "config/experiment-building-gemma4-12b.json")


@unittest.skipUnless(os.environ.get("LAB_TEST_DOCKER") == "1", "opt-in Docker tests")
class DockerSandboxTests(unittest.TestCase):
    def test_stdout(self):
        result = execute("print(6 * 7)", "http://unused", CONFIG)
        self.assertIsNone(result["error"])
        self.assertEqual(result["stdout"].strip(), "42")

    def test_no_network(self):
        code = (
            "import socket\n"
            "try:\n"
            "    socket.create_connection(('1.1.1.1', 80), timeout=1)\n"
            "    print('UNEXPECTED_NETWORK')\n"
            "except OSError:\n"
            "    print('NETWORK_BLOCKED')\n"
        )
        result = execute(code, "http://unused", CONFIG)
        self.assertIsNone(result["error"])
        self.assertIn("NETWORK_BLOCKED", result["stdout"])

    def test_no_newline_cannot_bypass_timeout(self):
        code = "import sys\nsys.stdout.write('partial'); sys.stdout.flush()\nwhile True: pass"
        result = execute(code, "http://unused", CONFIG, timeout=3)
        self.assertIn("time limit", result["error"])

    def test_admin_rpc_is_denied(self):
        result = execute(
            "from dt_http import request\nprint(request('POST', '/admin/advance', {}))",
            "http://unused", CONFIG)
        self.assertIsNotNone(result["error"])
        self.assertIn("Only documented public DT endpoints", result["stdout"])


if __name__ == "__main__":
    unittest.main()
