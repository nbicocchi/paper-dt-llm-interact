"""Read-only re-scoring of archived raw responses, with original delivery preserved."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil

from .evaluation import PROTOCOL_VERSION, assess
from .runner import file_hashes, save, write_report
from .runtime import ROOT
from .tasks import Task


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
    schedule = read_input(source / "schedule.json")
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
    rows = []
    for index, (repetition, task_id, variant) in enumerate(schedule, 1):
        name = f"{index:03d}-{task_id}-{variant}-r{repetition}"
        original = source / name
        destination = output / name
        destination.mkdir()
        row = {"task_id": task_id, "variant": variant, "repetition": repetition,
               "checks": {"pass": False, "strict_task_pass": False},
               "agent_status": "scheduled_unfinished"}
        failure = original / "infrastructure-error.json"
        if failure.exists():
            error = read_input(failure)
            save(destination / "infrastructure-error.json", error)
            row.update(error, agent_status="infrastructure_error")
        elif (original / "result.json").exists():
            task_data = read_input(original / "task.json")
            result_file = original / "result.json"
            result = read_input(result_file)
            task = Task(task_data["id"], task_data["prompt"], task_data["expected"],
                        tuple(task_data["action_values"]), task_data["tolerance"])
            before = {key: values[-1] for key, values in task_data["ground_truth_before"].items()}
            after = {key: values[-1] for key, values in result["ground_truth_after"].items()}
            checks, response = assess(task, result["agent"], result["actions"], before, after)
            save(destination / "task.json", task_data)
            save(destination / "assessment.json", {
                "original_result": str(result_file), "original_checks": result["checks"],
                "checks": checks, "response_assessment": response,
                "delivery_policy": "Observed historical delivery; not replayed under the new online parser",
            })
            agent = result["agent"]
            row.update(checks=checks, agent_status=agent["status"], seconds=agent["seconds"],
                       tool_calls=len(agent["steps"]), retries=agent["retries"])
        rows.append(row)
    manifest = {
        "kind": "offline_reanalysis", "evaluation_protocol": PROTOCOL_VERSION,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "original_run": str(source), "source_sha256": hashes, "inputs_sha256": inputs,
        "selection": original_manifest.get("selection", {}),
        "original_evaluation_protocol": original_manifest.get("evaluation_protocol"),
        "delivery_policy": "Preserve recorded agent statuses, including historical invalid deliveries",
        "task_policy": "Use saved task definitions/tolerances; no prompt changes or inference",
    }
    for relative, expected_hash in inputs.items():
        if hashlib.sha256((source / relative).read_bytes()).hexdigest() != expected_hash:
            raise RuntimeError(f"Source changed during reanalysis: {relative}")
    save(output / "manifest.json", manifest)
    write_report(output, rows)
    with (output / "report.md").open("a") as report:
        report.write(f"\nOffline reanalysis of `{source.name}`. Original files are unchanged. "
                     "Delivery/retry/action histories are observed, not simulated under the new parser.\n")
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
