"""Package entry points and nested source archiving."""
from importlib.util import find_spec
import subprocess
import sys
import unittest

from lab.execution.runner import file_hashes
from lab.paths import ROOT


class PackageTests(unittest.TestCase):
    def test_package_commands(self):
        modules = {
            "runner": "execution.runner",
            "setup": "execution.setup",
            "benchmark": "execution.benchmark",
            "battery": "tasks.battery",
            "export": "reporting.export",
            "reanalyse": "reporting.reanalyse",
            "coverage": "reporting.coverage",
        }
        for name, target in modules.items():
            with self.subTest(command=name):
                self.assertIsNone(find_spec(f"lab.{name}"))
                result = subprocess.run(
                    [sys.executable, "-m", f"lab.{target}", "--help"],
                    capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage:", result.stdout)

    def test_nested_source_archive(self):
        hashes = file_hashes()
        for path in (ROOT / "lab").rglob("*.py"):
            self.assertIn(str(path.relative_to(ROOT)), hashes)
        self.assertIn("pyproject.toml", hashes)
