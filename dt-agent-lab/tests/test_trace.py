"""Readable transcripts and raw snapshots, entirely offline."""
import copy
import json
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lab.agent import definitions, run_agent
from lab.runner import run_task
from lab.tasks import Task
from lab.trace import trial_name, write_trace


CONFIG = {
    "backend": "ollama", "model": "mock", "ollama_url": "http://unused",
    "generation": {"seed": 42}, "thinking": False,
    "step_seconds": 300, "task_timeout_seconds": 30, "request_timeout_seconds": 10,
    "max_model_turns": 8, "max_tool_calls": 8, "validation_retries": 1,
}
TASK = {"id": "test", "prompt": "Read temperature", "expected": {"t": 18},
        "action_values": [], "tolerance": 0.02}


def message(content="", calls=None):
    return {"message": {"role": "assistant", "content": content,
                        "tool_calls": calls or []}}


def call(name, arguments):
    return {"function": {"name": name, "arguments": arguments}}


class TraceTests(unittest.TestCase):
    def test_directory_name_is_shared_task_number_then_task_and_variant(self):
        self.assertEqual(trial_name(1, "code", "building.hypothetical"),
                         "001-building-hypothetical-code")
        self.assertEqual(trial_name(24, "tools", "building.direct_action"),
                         "024-building-direct-action-tools")
        for variant in ("code", "tools", "claims", "validated"):
            self.assertEqual(trial_name(1, variant, "building.hypothetical"),
                             f"001-building-hypothetical-{variant}")
        self.assertEqual(trial_name(1, "code", "building.hypothetical", 1),
                         "001-building-hypothetical-code-r2")

    @patch("lab.agent.execute", return_value={
        "stdout": "18\n", "http_calls": [{"method": "GET", "path": "/state"}],
        "error": None})
    @patch("lab.agent.public_request", return_value={"value": 18})
    @patch("lab.agent.request")
    def test_all_variants_include_context_tools_every_exchange_and_gate(self, model, public, execute):
        for variant in ("code", "tools", "claims", "validated"):
            name = "execute_python" if variant == "code" else "read_property"
            args = {"code": "print(18)"} if variant == "code" else {"key": "zoneTemperature"}
            responses = [message(calls=[call(name, args)])]
            if variant in ("claims", "validated"):
                responses.append(message(calls=[call("declare_claim",
                    {"key": "t", "value": 18, "evidence_steps": [1]})]))
            responses.append(message('{"answers":{"t":18}}'))
            if variant == "validated":
                responses.append(message('{"answers":{"t":18},"claim_keys":["t"]}'))
            model.side_effect = responses
            snapshots = []
            agent = run_agent(CONFIG, "http://unused", TASK["prompt"], variant, 42,
                              tolerance=TASK["tolerance"],
                              progress=lambda value: snapshots.append(copy.deepcopy(value)))
            self.assertEqual(len(snapshots[0]["messages"]), 2)
            record = {"variant": variant, "repetition": 0, "state": "completed",
                      "tools": definitions(variant), "agent": agent, "actions": [],
                      "checks": {"strict_task_pass": True}}
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                write_trace(root, TASK, record, CONFIG)
                text = (root / "trace.md").read_text()
                self.assertEqual(text.count("You operate building-1"), 1)
                self.assertEqual(text.count("Read temperature"), 1)
                self.assertIn("Risultato dello strumento", text)
                self.assertIn('"value": 18' if variant != "code" else "print(18)", text)
                self.assertIn("Risposte attese", text)
                if variant == "code":
                    self.assertIn('"http_calls"', text)
                if variant in ("claims", "validated"):
                    self.assertIn('"evidence_steps"', text)
                if variant == "validated":
                    self.assertIn("Deterministic structural validation failed", text)
                    self.assertEqual(text.count('"claim_keys": ['), 1)

    def test_incomplete_and_blocked_and_markdown_output_remain_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = {"variant": "validated", "repetition": 0, "state": "in_progress",
                      "agent": {"messages": [{"role": "assistant",
                                             "content": "```json\nbroken\n```"}]}}
            write_trace(root, TASK, record, CONFIG)
            text = (root / "trace.md").read_text()
            self.assertIn("````text", text)
            self.assertIn("Prova non completata", text)
            self.assertNotIn("| Task superato | Sì", text)
            record["agent"]["status"] = "blocked"
            write_trace(root, TASK, record, CONFIG)
            self.assertIn("Risposta bloccata: non consegnata", (root / "trace.md").read_text())

    @patch("lab.runner.assess", return_value=({"strict_task_pass": True}, {}))
    @patch("lab.runner.run_agent")
    @patch("lab.runner.request", return_value=[])
    @patch("lab.runner.twin")
    @patch("lab.runner.make_building_task", return_value=Task("test", "Read temperature", {"t": 18}))
    @patch("lab.runner.oracle", return_value={"time": [1000], "reaTZon_y": [291.15]})
    @patch("lab.runner.prepare", return_value={"time": 1000})
    def test_runner_has_one_readable_file_and_one_partial_then_final_raw_result(
            self, prepare, oracle, make_task, twin, request, agent, assess):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "trial"

            @contextmanager
            def fake_twin(config, test_id, raw):
                self.assertEqual(raw, root / "raw")
                (raw / "wldt.log").write_text("offline")
                yield "http://unused", "token"

            twin.side_effect = fake_twin

            def fake_agent(*args, tolerance, progress):
                self.assertEqual(tolerance, 0.02)
                snapshot = {"messages": [{"role": "system", "content": "context"},
                                        {"role": "user", "content": "Read temperature"}],
                            "steps": [], "claims": [], "attempts": [], "generations": []}
                progress(snapshot)
                partial = json.loads((root / "raw/result.json").read_text())
                self.assertEqual(partial["state"], "in_progress")
                self.assertIn("context", (root / "trace.md").read_text())
                return dict(snapshot, status="delivered", seconds=1, retries=0)

            agent.side_effect = fake_agent
            lifecycle = []

            @contextmanager
            def fresh_session(config, raw):
                lifecycle.append(("load", raw))
                try:
                    yield
                finally:
                    lifecycle.append(("unload", raw))

            with patch("lab.runner.model_session", side_effect=fresh_session):
                run_task(CONFIG, "test-id", "test", "tools", 0, root)
                first_root = root
                root = Path(directory) / "second-trial"
                run_task(CONFIG, "test-id", "test", "tools", 0, root)
            self.assertEqual(lifecycle, [
                ("load", first_root / "raw"), ("unload", first_root / "raw"),
                ("load", root / "raw"), ("unload", root / "raw")])
            self.assertEqual({p.name for p in root.iterdir()}, {"trace.md", "raw"})
            self.assertEqual({p.name for p in (root / "raw").iterdir()},
                             {"task.json", "result.json", "wldt.log"})
            final = json.loads((root / "raw/result.json").read_text())
            self.assertEqual(final["state"], "completed")
            self.assertTrue(final["checks"]["strict_task_pass"])
            self.assertIn("Simulazione avanzata", (root / "trace.md").read_text())
