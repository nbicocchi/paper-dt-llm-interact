"""Readable transcripts and raw snapshots, entirely offline."""
import copy
import json
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lab.agent import definitions, run_agent
from lab.runner import run_task, write_report
from lab.tasks import Task
from lab.trace import trial_name, write_trace
from lab.scheduling import make_schedule


CONFIG = {
    "backend": "ollama", "model": "mock", "ollama_url": "http://unused",
    "generation": {"seed": 42}, "thinking": False,
    "step_seconds": 300, "history_steps": 12, "task_timeout_seconds": 30, "request_timeout_seconds": 10,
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
    def test_live_report_keeps_unfinished_scheduled_trials_in_denominator(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schedule.json").write_text(json.dumps(
                make_schedule(["a", "b"], {"a": ["current"], "b": ["current"]}, ["tools"], 1)))
            (root / "manifest.json").write_text('{"selection":{"tasks":["a","b"]}}')
            rows = [{"task_id": "a", "condition_id": "current", "variant": "tools", "repetition": 0,
                     "agent_status": "delivered", "checks": {"strict_task_pass": True}}]
            write_report(root, rows)
            saved = json.loads((root / "summary.json").read_text())
            self.assertEqual(len(saved), 2)
            self.assertEqual(saved[1]["agent_status"], "scheduled_unfinished")
            self.assertFalse(saved[1]["checks"]["strict_task_pass"])
            self.assertEqual(len(rows), 1)
            text = (root / "report.md").read_text()
            self.assertIn("| tools | 2 |", text)

    def test_report_separates_orchestration_failure_stages(self):
        rows = [{"variant": "tools", "agent_status": "orchestration_error",
                 "orchestration": {"failure_stage": stage}, "checks": {"pass": False}}
                for stage in ("planning", "subtask_execution", "final_delivery")]
        with tempfile.TemporaryDirectory() as directory:
            write_report(Path(directory), rows)
            text = (Path(directory) / "report.md").read_text()
        self.assertIn("Orchestration failure stages", text)
        self.assertIn("| tools | 1 | 1 | 1 |", text)
        self.assertIn("not task correctness", text)

    def test_orchestrated_trace_shows_plan_phases_and_global_budget(self):
        record = {
            "variant": "tools", "repetition": 0, "state": "in_progress",
            "agent": {"architecture": "orchestrated", "planner": "external",
                      "plan": {"steps": []}, "budget": {"model_turns": 3},
                      "phases": [{"id": "read", "state": "delivered", "tools": ["read_property"]},
                                 {"id": "act", "state": "skipped", "reason": "condition not satisfied"},
                                 {"id": "final", "state": "in_progress", "tools": []}],
                      "messages": [{"role": "user", "content": "phase context",
                                    "orchestration_phase": "read"}]}}
        with tempfile.TemporaryDirectory() as directory:
            write_trace(Path(directory), TASK, record, CONFIG)
            text = (Path(directory) / "trace.md").read_text()
        self.assertIn("## Orchestrazione", text)
        self.assertIn("condition not satisfied", text)
        self.assertIn('"model_turns": 3', text)
        self.assertIn("Fase: `read`", text)
        self.assertIn("strumenti: nessuno", text)

    def test_runner_dispatches_orchestration_and_advances_only_once(self):
        config = dict(CONFIG, architecture="orchestrated",
                      orchestration={"planner": "external", "max_steps": 8, "max_output_tokens": 1000})
        result = {"status": "delivered", "seconds": 1, "steps": [], "retries": 0}
        @contextmanager
        def fake_twin(*args):
            yield "http://dt", "token"

        with tempfile.TemporaryDirectory() as directory, \
                patch("lab.runner.condition_parameters", return_value={}), \
                patch("lab.runner.prepare", return_value={"time": 1000}), \
                patch("lab.runner.oracle", return_value={"time": [1000], "reaTZon_y": [291.15]}), \
                patch("lab.runner.make_building_task", return_value=Task("test", "Read temperature", {"t": 18})), \
                patch("lab.runner.twin", side_effect=fake_twin), \
                patch("lab.runtime.request", return_value=[]) as dt, \
                patch("lab.runner.run_orchestrated", return_value=result) as orchestrator, \
                patch("lab.runner.run_agent") as direct, \
                patch("lab.runner.assess", return_value=({"pass": True}, {})):
            run_task(config, "test-id", "test", "tools", 0, Path(directory) / "trial", condition_id="current")
        direct.assert_not_called()
        self.assertEqual(orchestrator.call_args.args[1:4], ("http://dt", "test", "Read temperature"))
        self.assertEqual([call.args[2] for call in dt.call_args_list],
                         ["/admin/advance", "/admin/actions"])

    def test_directory_name_is_shared_task_number_then_task_and_variant(self):
        for variant in ("code", "tools", "claims", "validated"):
            self.assertEqual(trial_name(1, variant, "building.signed_snapshot", 0, "current"),
                             f"001-building-signed-snapshot-{variant}-c-current")
        self.assertEqual(trial_name(3, "code", "building.exact_setpoint", 1, "target_22_5"),
                         "003-building-exact-setpoint-code-c-target_22_5-r2")
        self.assertNotEqual(
            trial_name(3, "code", "building.exact_setpoint", 0, "target_21"),
            trial_name(3, "code", "building.exact_setpoint", 0, "target_22_5"))

    @patch("lab.agent.execute", return_value={
        "stdout": "18\n", "http_calls": [{"method": "GET", "path": "/state"}],
        "error": None})
    @patch("lab.sandbox.public_request", return_value={"value": 18})
    @patch("lab.backends.request")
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
    @patch("lab.runtime.request", return_value=[])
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
                self.assertEqual(tolerance, {"__default__": 0.02})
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

            with patch("lab.runner.model_session", side_effect=fresh_session), \
                    patch("lab.runner.condition_parameters", return_value={}):
                run_task(CONFIG, "test-id", "test", "tools", 0, root, condition_id="current")
                first_root = root
                root = Path(directory) / "second-trial"
                run_task(CONFIG, "test-id", "test", "tools", 0, root, condition_id="current")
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
