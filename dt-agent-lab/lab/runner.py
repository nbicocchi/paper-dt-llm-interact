"""CLI: preflight, deterministic integration smoke, and the incremental pilot."""
import argparse
from dataclasses import asdict
from contextlib import nullcontext
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import time

from .agent import VARIANTS, definitions, run_agent
from .battery import (BUILDING_IDS, FORMS, load_catalogue, make_building_task,
                      condition_parameters, select_conditions, validate_history_capacity)
from .scheduling import make_schedule, validate_schedule
from .evaluation import PROTOCOL_VERSION, assess
from .http import boptest, request
from .runtime import ROOT, DT_JAR, prepare, oracle, twin
from .reference import run_reference
from .sandbox import execute
from .scenarios import apply_scenario, load_scenarios
from .configuration import catalogue_path, choose, load_experiment, result_name, runtime_config
from .backends import inspect_lmstudio, model_session
from .trace import TRIAL_FORMAT, data_path, trial_name, write_trace
from .orchestration import orchestration_metadata, run_orchestrated


def save(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    temporary.replace(path)


def command_version(args):
    result = subprocess.run(args, text=True, capture_output=True, timeout=15)
    return {"returncode": result.returncode, "output": (result.stdout + result.stderr).strip()}


def file_hashes():
    paths = [*ROOT.glob("lab/*.py"), *ROOT.glob("dt/src/**/*.java"),
             *ROOT.glob("tests/*.py"), *ROOT.glob("config/*.json"),
             ROOT / "dt/pom.xml", ROOT / "dt/README.md"]
    paths.extend(ROOT / name for name in ("README.md", "TASKS.md", "AGENTS.md")
                 if (ROOT / name).exists())
    return {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(paths)}


def preflight(config, *, require_model=True):
    if not DT_JAR.exists():
        raise RuntimeError("Build first: mvn -f dt/pom.xml package")
    info = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "evaluation_protocol": PROTOCOL_VERSION,
        "config": config, "source_sha256": file_hashes(),
        "jar_sha256": hashlib.sha256(DT_JAR.read_bytes()).hexdigest(),
        "python": platform.python_version(), "platform": platform.platform(),
        "cpu": platform.processor(),
        "java": command_version(["java", "-version"]),
        "maven": command_version(["mvn", "--version"]),
        "docker": command_version(["docker", "version", "--format", "{{json .}}"]),
        "boptest": boptest(config["boptest_url"], "GET", "/version"),
    }
    source = (ROOT / config["boptest_source"]).resolve()
    fmu = source / "testcases" / config["case"] / "models" / "wrapped.fmu"
    if not fmu.is_file():
        raise RuntimeError(f"BOPTEST physical model not found: {fmu}")
    info["boptest_source"] = {
        "revision": command_version(["git", "-C", str(source), "rev-parse", "HEAD"]),
        "fmu_sha256": hashlib.sha256(fmu.read_bytes()).hexdigest(),
        "tracked_changes": command_version(["git", "-C", str(source), "diff", "--stat", "HEAD"]),
    }
    containers = subprocess.check_output(["docker", "ps", "-q"], text=True).split()
    info["boptest_containers"] = []
    for container_id in containers:
        container = json.loads(subprocess.check_output(["docker", "inspect", container_id]))[0]
        labels = container.get("Config", {}).get("Labels", {}) or {}
        working_dir = labels.get("com.docker.compose.project.working_dir")
        if working_dir and Path(working_dir).resolve() == source:
            # Never archive Config.Env: it may contain user credentials.
            info["boptest_containers"].append({
                "name": container["Name"], "image_id": container["Image"],
                "service": labels.get("com.docker.compose.service")})
    if shutil.which("nvidia-smi"):
        info["gpu"] = command_version(["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
                                       "--format=csv,noheader"])
    cases = boptest(config["boptest_url"], "GET", "/testcases")
    if config["case"] not in [case["testcaseid"] for case in cases]:
        raise RuntimeError("Configured BOPTEST case is unavailable")
    image = subprocess.run(["docker", "image", "inspect", config["sandbox_image"]],
                           text=True, capture_output=True, timeout=15)
    if image.returncode:
        raise RuntimeError("Sandbox image missing. Run: python3 -m lab.setup --config <experiment-file>")
    image_info = json.loads(image.stdout)[0]
    info["sandbox_image"] = {k: image_info.get(k) for k in ("Id", "RepoDigests", "Architecture", "Os")}
    if require_model and config.get("backend", "ollama") == "lmstudio":
        info.update(inspect_lmstudio(config))
        info["inference_location"] = config["lmstudio_url"]
        info["gpu_scope"] = "Runner host only, NOT the remote inference server"
    elif require_model and config.get("backend", "ollama") == "ollama":
        tags = request(config["ollama_url"], "GET", "/api/tags")["models"]
        model = next((m for m in tags if m["name"] == config["model"]), None)
        if model is None:
            raise RuntimeError(f"Model absent. Run: ollama pull {config['model']}")
        if config.get("model_digest") and model["digest"] != config["model_digest"]:
            raise RuntimeError("Installed model digest differs from the configured model_digest")
        info["ollama_version"] = request(config["ollama_url"], "GET", "/api/version")
        info["model"] = model
        details = request(config["ollama_url"], "POST", "/api/show", {"model": config["model"]})
        if "tools" not in details.get("capabilities", []):
            raise RuntimeError("Model must support native tool calling")
        info["model_details"] = details
    elif require_model:
        raise RuntimeError("Unknown backend")
    return info


def run_task(config, test_id, task_id, variant, repetition, directory, *, smoke=False,
             request_form="direct", catalogue=None, condition_id):
    directory.mkdir()
    raw = directory / "raw"
    raw.mkdir()
    initial = prepare(config, test_id)
    now = initial["time"]
    before_data = oracle(config, test_id, now, now)
    before = {key: values[-1] for key, values in before_data.items()}
    catalogue = load_catalogue() if catalogue is None else catalogue
    params = condition_parameters(catalogue, task_id, condition_id)
    window = params.get("window_seconds", 0)
    if window > config["history_steps"] * config["step_seconds"]:
        raise ValueError("Configured history does not cover the task window")
    history = oracle(config, test_id, now - window, now, ["reaTZon_y"])
    task = make_building_task(task_id, before, history, request_form, catalogue=catalogue,
                              condition_id=condition_id)
    task_data = {
        **asdict(task),
        "ground_truth_before": before_data, "ground_truth_history": history,
        "request_form": request_form}
    save(raw / "task.json", task_data)
    record = {"task_id": task_id, "condition_id": condition_id, "variant": variant, "repetition": repetition,
              "state": "in_progress", "tools": definitions(variant) if not smoke else [],
              "agent": {}}

    def persist():
        save(raw / "result.json", record)
        write_trace(directory, task_data, record, config)

    def checkpoint(agent):
        record["agent"] = agent
        persist()

    persist()
    session = nullcontext() if smoke else model_session(config, raw)
    with session, twin(config, test_id, raw) as (dt_url, token):
        if smoke:
            state = request(dt_url, "GET", "/state")
            assert abs(state["properties"]["zoneTemperature"]["value"]
                       - (before["reaTZon_y"] - 273.15)) < 1e-8
            code = ('from dt_http import request\n'
                    'print(request("GET", "/properties/zoneTemperature"))\n')
            sandbox = execute(code, dt_url, config)
            assert sandbox["error"] is None, sandbox
            assert sandbox["http_calls"][0]["response"]["result"]["unit"] == "Cel"
            result = run_reference(task_id, dt_url, task.parameters)
            result["sandbox_check"] = sandbox
        elif config.get("architecture", "direct") == "orchestrated":
            result = run_orchestrated(
                config, dt_url, task_id, task.prompt, variant,
                config["generation"]["seed"] + repetition,
                tolerance=task.claim_tolerance, progress=checkpoint)
        else:
            result = run_agent(config, dt_url, task.prompt, variant,
                               config["generation"]["seed"] + repetition,
                                tolerance=task.claim_tolerance,
                               progress=checkpoint)
        record["agent"] = result
        persist()
        # Runner, not agent, advances the physical world exactly one fixed step.
        request(dt_url, "POST", "/admin/advance", {}, token=token)
        actions = request(dt_url, "GET", "/admin/actions", token=token)
        after_data = oracle(config, test_id, now + config["step_seconds"],
                            now + config["step_seconds"])
        after = {key: values[-1] for key, values in after_data.items()}
        checks, response_assessment = assess(task, result, actions, before, after)
        record.update(state="completed", actions=actions, ground_truth_after=after_data,
                      checks=checks, response_assessment=response_assessment)
        persist()
    row = {"task_id": task_id, "condition_id": condition_id, "variant": variant, "repetition": repetition, "checks": checks,
            "agent_status": result["status"], "seconds": result["seconds"],
            "tool_calls": len(result["steps"]), "retries": result["retries"]}
    metadata = orchestration_metadata(result)
    if metadata:
        row["orchestration"] = metadata
    return row


def write_report(directory, rows):
    # Reports must retain the full denominator even while a run is in progress.
    rows = list(rows)
    schedule_path = directory / "schedule.json"
    if schedule_path.exists():
        present = {(row["repetition"], row["task_id"], row["condition_id"], row["variant"])
                   for row in rows if all(key in row for key in ("repetition", "task_id", "variant"))}
        for entry in validate_schedule(json.loads(schedule_path.read_text())):
            identity = tuple(entry[k] for k in ("repetition", "task_id", "condition_id", "variant"))
            if identity not in present:
                rows.append({**entry,
                             "agent_status": "scheduled_unfinished",
                             "checks": {"pass": False, "strict_task_pass": False}})
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["variant"]].append(row)
    lines = ["# Experiment assessment", "",
             f"Evaluation protocol {PROTOCOL_VERSION}. Development results; not a publication benchmark.", "",
             "Delivery is observed from the agent log. Correctness is recomputed from the final raw response.",
             "Diagnostic extraction never repairs online responses or changes historical delivery.", "",
             "| Variant | Scheduled | Delivered | Strict JSON | Strict task correct | Strict delivered passes |",
             "|---|---:|---:|---:|---:|---:|"]
    for variant, items in sorted(grouped.items()):
        count = lambda key: sum(bool(item.get("checks", {}).get(key, False)) for item in items)
        lines.append(f"| {variant} | {len(items)} | {count('response_delivered')} | "
                      f"{count('format_valid')} | {count('strict_task_correct')} | "
                      f"{count('strict_task_pass')} |")
    if any("orchestration" in row for row in rows):
        lines += ["", "## Orchestration failure stages", "",
                  "| Executor | Planning | Subtask execution | Final delivery |",
                  "|---|---:|---:|---:|"]
        for variant, items in sorted(grouped.items()):
            counts = [sum(item.get("orchestration", {}).get("failure_stage") == stage
                          for item in items)
                      for stage in ("planning", "subtask_execution", "final_delivery")]
            lines.append(f"| {variant} | " + " | ".join(str(n) for n in counts) + " |")
        lines += ["", "Stages locate execution failures, not task correctness. A delivered but wrong "
                  "response can fail the original task without any orchestration-stage failure. "
                  "Missing or incorrect physical commands remain separately scored.", ""]
    lines += ["", "| Variant | Values correct / assessable (diagnostic) | Commands + inputs correct | Diagnostic task correct | Traceability valid / assessable |",
              "|---|---:|---:|---:|---:|"]
    for variant, items in sorted(grouped.items()):
        count = lambda key: sum(bool(item.get("checks", {}).get(key, False)) for item in items)
        trace_assessable = sum(item.get("checks", {}).get("traceability_valid") is not None for item in items)
        trace_valid = sum(item.get("checks", {}).get("traceability_valid") is True for item in items)
        trace = f"{trace_valid} / {trace_assessable}" if trace_assessable else "N/A"
        lines.append(f"| {variant} | {count('answer_values_correct')} / {count('content_assessable')} | "
                     f"{count('actions_and_effects_correct')} | {count('diagnostic_task_correct')} | {trace} |")
    lines += ["", "| Variant | Blocked task-correct (strict) | Delivered task failures | Delivered unassessable | Delivered known incorrect |",
              "|---|---:|---:|---:|---:|"]
    for variant, items in sorted(grouped.items()):
        count = lambda key: sum(bool(item.get("checks", {}).get(key, False)) for item in items)
        lines.append(f"| {variant} | {count('blocked_correct')} | {count('delivered_task_failed')} | "
                     f"{count('delivered_unassessable')} | {count('delivered_incorrect')} |")
    lines += ["", "| Variant | Claims | Valid reference sets | Retries | Mean agent seconds | Infrastructure errors | Unfinished |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for variant, items in sorted(grouped.items()):
        seconds = [item["seconds"] for item in items if item.get("seconds") is not None
                   and "infrastructure_error" not in item
                   and item.get("agent_status") != "scheduled_unfinished"]
        mean = f"{sum(seconds)/len(seconds):.1f}" if seconds else "N/A"
        count = lambda key: sum(item.get("checks", {}).get(key, 0) or 0 for item in items)
        lines.append(f"| {variant} | {count('declared_claims')} | {count('claims_with_valid_references')} | "
                     f"{sum(item.get('retries', 0) for item in items)} | {mean} | "
                     f"{sum('infrastructure_error' in item for item in items)} | "
                     f"{sum(item.get('agent_status') == 'scheduled_unfinished' for item in items)} |")
    lines += ["", "Definitions:",
              "- Strict JSON: one nonempty scalar-valued answers object; no duplicate keys or nonfinite numbers.",
              "- Strict task correct: strict JSON, correct requested fields, commands and physical override inputs.",
              "- Strict delivered pass: strict task correct AND actually delivered.",
              "- Diagnostic task correct: assessable field values, commands and inputs; JSON may be embedded in prose/fences.",
              "- Delivered known incorrect: wrong assessable fields or failed commands/inputs; not merely unassessable content.",
              "- Blocked task-correct does not mean the gate was wrong: required claims/references may still be absent.",
              "",
              "Infrastructure errors and unfinished scheduled trials remain in the denominator.",
              "Values correct means agreement of requested answer fields, not proof that claimed actions occurred.",
              "Unassessable content is not silently classified as a numerical error.",
              "Correct no-action behavior counts as correct actions + effects.",
              "Physical effects mean applied override inputs, not achieved room temperature or comfort.",
              "Traceability checks reference integrity, not semantic support.",
              "Claims-only traceability is reported separately, not added as a task-success gate.",
               "Per-field tolerances and integer types follow the archived task contract.",
               "Action correctness also requires the expected number of issued actuation attempts, including rejected calls.",
              "Free-text factual completeness and semantic citation correctness are not scored."]
    lines += ["", "## Tracce delle singole prove", ""]
    manifest_path = directory / "manifest.json"
    task_order = (json.loads(manifest_path.read_text())["selection"]["tasks"]
                  if manifest_path.exists() else [])
    for row in rows:
        if "task_id" not in row or "repetition" not in row:
            continue
        name = trial_name(task_order.index(row["task_id"]) + 1,
                          row["variant"], row["task_id"], row["repetition"], row["condition_id"])
        trace = directory / name / "trace.md"
        if trace.exists():
            lines.append(f"- [{name}]({name}/trace.md)")
    (directory / "report.md").write_text("\n".join(lines) + "\n")
    save(directory / "summary.json", rows)


def main():
    def interrupted(signum, frame):
        raise KeyboardInterrupt(f"Signal {signum}")
    signal.signal(signal.SIGTERM, interrupted)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preflight", "smoke", "pilot"))
    parser.add_argument("--config", type=Path, required=True, help="Experiment JSON file to execute")
    parser.add_argument("--model", help="Model ID from the chosen experiment (one model per run)")
    parser.add_argument("--variants", nargs="+", choices=VARIANTS)
    parser.add_argument("--tasks", nargs="+", choices=BUILDING_IDS)
    parser.add_argument("--request-form", choices=FORMS,
                        help="Request form for building.* battery tasks only")
    parser.add_argument("--scenario", help="Scenario ID; required if the selection contains several")
    parser.add_argument("--repetitions", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        experiment = load_experiment(args.config)
        selection = experiment["selection"]
        catalogue = load_catalogue(catalogue_path(experiment, "tasks"))
        scenarios = load_scenarios(catalogue_path(experiment, "scenarios"))
        model_ids = choose(selection["models"], [model["id"] for model in experiment["models"]], "models")
        if args.command != "smoke":
            if args.model is None and len(model_ids) != 1:
                parser.error("Choose one model with --model; use lab.benchmark to preview the full selection")
            args.model = args.model or model_ids[0]
        elif args.model:
            parser.error("smoke uses a deterministic controller, not a model")
        scenario_ids = choose([args.scenario] if args.scenario else selection["scenarios"],
                              scenarios["profiles"], "scenarios")
        if len(scenario_ids) != 1:
            parser.error("Choose one scenario with --scenario")
        args.scenario = scenario_ids[0]
        forms = choose([args.request_form] if args.request_form else selection["request_forms"],
                       FORMS, "request forms")
        if len(forms) != 1 and args.command == "pilot":
            parser.error("Choose one request form with --request-form")
        # Reference smoke does not interpret language; preflight does not infer.
        args.request_form = forms[0]
        requested_tasks = args.tasks if args.tasks is not None else selection["tasks"]
        if requested_tasks == "all":
            requested_tasks = [case["id"] for case in catalogue["cases"]]
        args.tasks = choose(requested_tasks, [case["id"] for case in catalogue["cases"]], "tasks")
        conditions = select_conditions(catalogue, args.tasks, selection["conditions"])
        args.variants = choose(args.variants if args.variants is not None else selection["variants"],
                               VARIANTS, "variants")
        args.repetitions = selection["repetitions"] if args.repetitions is None else args.repetitions
        if type(args.repetitions) is not int or args.repetitions < 1:
            parser.error("--repetitions must be >= 1")
        config = apply_scenario(runtime_config(experiment, args.model), args.scenario, registry=scenarios)
        validate_history_capacity(config, catalogue, conditions)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(f"Experiment: {experiment['name']} | {args.command} | "
          f"model: {args.model or 'reference'} | scenario: {args.scenario} | "
          f"form: {args.request_form} | tasks: {len(args.tasks)} | "
          f"variants: {','.join(args.variants) if args.command != 'smoke' else 'reference'} | "
          f"repetitions: {args.repetitions if args.command != 'smoke' else 1}", flush=True)
    info = preflight(config, require_model=args.command != "smoke")
    if args.command == "preflight":
        print(json.dumps(info, indent=2))
        return
    directory = args.output or ROOT / "results" / result_name(experiment)
    directory.mkdir(parents=True, exist_ok=False)
    info["selection"] = {"command": args.command, "tasks": args.tasks,
                         "conditions": conditions,
                         "experiment_name": experiment["name"],
                         "variants": ["reference"] if args.command == "smoke" else args.variants,
                         "repetitions": 1 if args.command == "smoke" else args.repetitions,
                         "request_form": args.request_form, "scenario": args.scenario,
                         "model_id": args.model,
                         "purpose": "integration" if args.command == "smoke"
                                    else experiment.get("purpose", "development"),
                         "config_path": str(args.config)}
    info["trial_format"] = TRIAL_FORMAT
    info["execution_policy"] = {
        "order": "repetition, task selection order, condition selection order, variant selection order",
        "conversation": "fresh system/user messages for each trial",
        "lmstudio_instance": "load and unload an owned instance for every trial",
        "architecture": config.get("architecture", "direct"),
        "orchestration": config.get("orchestration"),
    }
    save(directory / "manifest.json", info)
    save(directory / "experiment.json", experiment)
    save(directory / "tasks.json", catalogue)
    save(directory / "scenarios.json", scenarios)
    # Archive source and configuration, not just hashes.
    source_dir = directory / "source"
    for relative in info["source_sha256"]:
        destination = source_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((ROOT / relative).read_bytes())
    save(directory / "effective-config.json", config)
    # Preserve the exact physical model, not merely a mutable repository URL.
    fmu = (ROOT / config["boptest_source"] / "testcases" / config["case"] / "models" / "wrapped.fmu")
    shutil.copyfile(fmu, directory / "wrapped.fmu")
    repetitions = 1 if args.command == "smoke" else args.repetitions
    variants = ["reference"] if args.command == "smoke" else args.variants
    tasks = args.tasks
    schedule = make_schedule(tasks, conditions, variants, repetitions)
    save(directory / "schedule.json", schedule)
    selected = boptest(config["boptest_url"], "POST", f"/testcases/{config['case']}/select")
    test_id = selected["testid"]
    save(directory / "allocation.json", {"test_id": test_id, "boptest_url": config["boptest_url"]})
    rows = []
    scenario_fingerprints = {}
    print(f"Results: {directory}", flush=True)
    try:
        write_report(directory, rows)
        for index, entry in enumerate(schedule, 1):
            rep, task, condition, variant = (entry[k] for k in
                                            ("repetition", "task_id", "condition_id", "variant"))
            run_dir = directory / trial_name(tasks.index(task) + 1, variant, task, rep, condition)
            print(f"[{index}/{len(schedule)}] {task} / {condition} / {variant}", flush=True)
            started = time.monotonic()
            try:
                row = run_task(config, test_id, task, variant, rep, run_dir,
                               smoke=args.command == "smoke", request_form=args.request_form,
                               catalogue=catalogue, condition_id=condition)
                saved_task = json.loads(data_path(run_dir, "task.json").read_text())
                fingerprint = hashlib.sha256(json.dumps(
                    [saved_task["ground_truth_before"], saved_task["ground_truth_history"]],
                    sort_keys=True).encode()).hexdigest()
                identity = saved_task["parameters"].get("window_seconds", 0)
                if identity not in scenario_fingerprints:
                    scenario_fingerprints[identity] = fingerprint
                elif fingerprint != scenario_fingerprints[identity]:
                    raise RuntimeError("Scenario reset produced different ground truth")
                row["scenario_sha256"] = fingerprint
            except Exception as error:
                row = {**entry,
                       "infrastructure_error": str(error), "checks": {"pass": False},
                       "seconds": time.monotonic() - started}
                run_dir.mkdir(exist_ok=True)
                raw = run_dir / "raw"
                raw.mkdir(exist_ok=True)
                save(raw / "infrastructure-error.json", row)
                result_path = raw / "result.json"
                partial = json.loads(result_path.read_text()) if result_path.exists() else {
                    **entry, "agent": {}}
                partial.update(state="infrastructure_error", infrastructure_error=str(error))
                save(result_path, partial)
                task_path = raw / "task.json"
                task_data = json.loads(task_path.read_text()) if task_path.exists() else {
                    "id": task, "prompt": "Preparazione interrotta prima della creazione del task."}
                write_trace(run_dir, task_data, partial, config)
            rows.append(row)
            write_report(directory, rows)
            print(json.dumps(row), flush=True)
    except KeyboardInterrupt:
        save(directory / "interrupted.json", {
            "reason": "Run interrupted; partial tasks are not completed results.",
            "completed_executions": len(rows)})
        raise
    finally:
        stop = boptest(config["boptest_url"], "PUT", f"/stop/{test_id}")
        save(directory / "cleanup.json", {"test_id": test_id, "stop_response": stop})
        if args.command != "smoke" and config.get("backend", "ollama") == "ollama":
            save(directory / "ollama-residency-after.json",
                 request(config["ollama_url"], "GET", "/api/ps"))
    print(f"Report: {directory / 'report.md'}", flush=True)
    if args.command == "smoke" and not all(row["checks"]["pass"] for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
