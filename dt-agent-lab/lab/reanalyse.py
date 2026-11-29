"""Read-only re-scoring of archived raw responses, with original delivery preserved."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil

from .evaluation import PROTOCOL_VERSION, assess
from .orchestration import orchestration_metadata
from .runner import file_hashes, save, write_report
from .runtime import ROOT
from .tasks import Task
from .trace import TRIAL_FORMAT, data_path, trial_name, write_trace
from .scheduling import validate_schedule


def reanalyse(source, output):
    source, output = Path(source).resolve(), Path(output).resolve()
    if output == source or source in output.parents or output in source.parents:
        raise ValueError("Output must be separate from the original run")
    if not (source / "manifest.json").is_file() or not (source / "schedule.json").is_file():
        raise ValueError("Source must be an original run with manifest.json and schedule.json")
    inputs = {}

    def read_input(path):
        raw = path.read_bytes()
        inputs[str(path.relative_to(source))] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)

    original_manifest = read_input(source / "manifest.json")
    if original_manifest.get("kind") == "offline_reanalysis":
        raise ValueError("Choose the original run, not a previous reanalysis")
    if original_manifest.get("trial_format") != TRIAL_FORMAT:
        raise ValueError(f"Unsupported trial format: expected {TRIAL_FORMAT}")
    schedule = validate_schedule(read_input(source / "schedule.json"))
    output.mkdir(parents=True, exist_ok=False)
    hashes = file_hashes()
    for relative in hashes:
        destination = output / "source" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, destination)
    save(output / "original-manifest.json", original_manifest)
    save(output / "schedule.json", schedule)
    for name in ("effective-config.json", "experiment.json", "tasks.json", "scenarios.json"):
        if (source / name).exists():
            save(output / name, read_input(source / name))
    config = json.loads((output / "effective-config.json").read_text())
    rows = []
    for entry in schedule:
        repetition, task_id, condition, variant = (entry[k] for k in
                                                  ("repetition", "task_id", "condition_id", "variant"))
        name = trial_name(original_manifest["selection"]["tasks"].index(task_id) + 1,
                          variant, task_id, repetition, condition)
        original = source / name
        destination = output / name
        destination.mkdir()
        (destination / "raw").mkdir()
        row = {**entry,
               "checks": {"pass": False, "strict_task_pass": False},
               "agent_status": "scheduled_unfinished"}
        failure = data_path(original, "infrastructure-error.json")
        if failure.exists():
            error = read_input(failure)
            save(data_path(destination, "infrastructure-error.json"), error)
            row.update(error, agent_status="infrastructure_error")
            result_file = data_path(original, "result.json")
            result = read_input(result_file) if result_file.exists() else {}
            result.update(variant=variant, repetition=repetition, state="infrastructure_error",
                          infrastructure_error=error["infrastructure_error"])
            save(data_path(destination, "result.json"), result)
            task_file = data_path(original, "task.json")
            task_data = read_input(task_file) if task_file.exists() else {
                "id": task_id, "prompt": "Task non disponibile: errore di preparazione."}
            if task_file.exists():
                save(data_path(destination, "task.json"), task_data)
            write_trace(destination, task_data, result, config)
        elif data_path(original, "result.json").exists():
            result_file = data_path(original, "result.json")
            result = read_input(result_file)
            if result.get("state") != "completed":
                save(data_path(destination, "result.json"), result)
                task_file = data_path(original, "task.json")
                if task_file.exists():
                    task_data = read_input(task_file)
                    save(data_path(destination, "task.json"), task_data)
                    write_trace(destination, task_data, result, config)
                rows.append(row)
                continue
            task_data = read_input(data_path(original, "task.json"))
            task = Task(task_data["id"], task_data["prompt"], task_data["expected"],
                        tuple(task_data["action_values"]), task_data["tolerance"],
                        task_data["condition_id"], task_data["parameters"],
                        task_data["answer_types"], task_data["numeric_tolerances"],
                        task_data["required_attempts"])
            before = {key: values[-1] for key, values in task_data["ground_truth_before"].items()}
            after = {key: values[-1] for key, values in result["ground_truth_after"].items()}
            checks, response = assess(task, result["agent"], result["actions"], before, after)
            save(data_path(destination, "task.json"), task_data)
            save(data_path(destination, "assessment.json"), {
                "original_result": str(result_file), "original_checks": result["checks"],
                "checks": checks, "response_assessment": response,
                "delivery_policy": "Preserve recorded delivery; offline parsing does not replay the agent",
            })
            agent = result["agent"]
            write_trace(destination, task_data, dict(result, checks=checks,
                        response_assessment=response), config)
            with (destination / "trace.md").open("a") as trace:
                trace.write("\nRianalisi offline: consegna, comandi e tentativi sono quelli "
                            "registrati; nessuna nuova inferenza.\n")
            row.update(checks=checks, agent_status=agent["status"], seconds=agent["seconds"],
                       tool_calls=len(agent["steps"]), retries=agent["retries"])
            metadata = orchestration_metadata(agent)
            if metadata:
                row["orchestration"] = metadata
        rows.append(row)
    manifest = {
        "kind": "offline_reanalysis", "evaluation_protocol": PROTOCOL_VERSION,
        "trial_format": TRIAL_FORMAT,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "original_run": str(source), "source_sha256": hashes, "inputs_sha256": inputs,
        "selection": original_manifest.get("selection", {}),
        "original_evaluation_protocol": original_manifest.get("evaluation_protocol"),
        "delivery_policy": "Preserve recorded agent statuses, including invalid deliveries",
        "task_policy": "Use saved task definitions/tolerances; no prompt changes or inference",
    }
    for relative, expected_hash in inputs.items():
        if hashlib.sha256((source / relative).read_bytes()).hexdigest() != expected_hash:
            raise RuntimeError(f"Source changed during reanalysis: {relative}")
    save(output / "manifest.json", manifest)
    write_report(output, rows)
    with (output / "report.md").open("a") as report:
        report.write(f"\nOffline reanalysis of `{source.name}`. Original files are unchanged. "
                      "Delivery/retry/action histories are recorded facts, not replayed agent behavior.\n")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    source = args.source.resolve()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = args.output or ROOT / "results" / (source.name.split("__")[0] + "-reanalysis__" + stamp)
    try:
        rows = reanalyse(source, output)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(f"Reanalysed {len(rows)} scheduled executions: {output / 'report.md'}")


if __name__ == "__main__":
    main()
