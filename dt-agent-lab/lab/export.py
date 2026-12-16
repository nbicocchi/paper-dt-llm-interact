"""Read-only result indexing/CSV export; no re-scoring or LLM judge."""
import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

from .runtime import ROOT
from .trace import TRIAL_FORMAT, data_path, trial_name
from .orchestration import orchestration_metadata
from .scheduling import validate_schedule
from .lmstudio_wire import LMStudioProfile

FIELDS = (
    "run_id", "execution_id", "purpose", "backend", "model", "model_variant",
    "quantization", "reasoning_requested", "lmstudio_profile", "scenario", "request_form", "task_id",
    "condition_id", "parameters", "variant", "repetition", "seed", "evaluation_protocol", "status",
    "boptest_case", "scenario_start", "warmup_seconds", "history_steps", "step_seconds",
    "accepted_actions_correct", "actuation_attempts", "expected_actuation_attempts", "attempts_correct",
    "format_valid", "content_assessable", "answer_values_correct",
    "actions_correct", "effect_correct", "diagnostic_task_correct", "pass",
    "traceability_valid", "blocked_content_correct", "delivered_incorrect",
    "seconds", "tool_calls", "retries", "prompt_tokens", "completion_tokens",
    "reasoning_tokens", "failure_dimensions", "error", "result_path", "task_path",
    "manifest_path", "assessment_path", "reasoning_observed", "reasoning_override_warning",
    "evaluation_kind", "original_run_id", "strict_answer_values_correct",
    "response_delivered", "strict_task_correct", "strict_task_pass",
    "delivered_task_failed", "delivered_invalid_format", "delivered_unassessable",
    "architecture", "planner", "orchestration_prompt_version", "failure_stage",
    "failed_phase", "task_catalogue_version", "model_size_bytes",
)


def token_counts(agent, backend):
    """Missing usage stays missing; tokenizers/backends are not equivalent."""
    generations = agent.get("generations") or []
    if not generations:
        return {}
    totals = defaultdict(int)
    known = defaultdict(int)
    for generation in generations:
        if backend == "lmstudio":
            usage = generation.get("usage") or {}
            values = {"prompt_tokens": usage.get("prompt_tokens"),
                      "completion_tokens": usage.get("completion_tokens"),
                      "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")}
        else:
            values = {"prompt_tokens": generation.get("prompt_eval_count"),
                      "completion_tokens": generation.get("eval_count")}
        for key, value in values.items():
            if type(value) is int:
                totals[key] += value
                known[key] += 1
    return {key: totals[key] for key in known if known[key] == len(generations)}


def collect_run(directory):
    manifest = json.loads((directory / "manifest.json").read_text())
    is_reanalysis = manifest.get("kind") == "offline_reanalysis"
    # A directory without an execution schedule is metadata, not trial evidence.
    if not (directory / "schedule.json").exists():
        return [], {"run_id": directory.name, "kind": "non_experimental_metadata"}
    if manifest.get("trial_format") != TRIAL_FORMAT:
        raise ValueError(f"Unsupported trial format: expected {TRIAL_FORMAT}")
    config = json.loads((directory / "effective-config.json").read_text())
    selection = manifest.get("selection", {})
    if not isinstance(selection.get("scenario"), str) or not selection["scenario"]:
        raise ValueError("Run manifest requires an explicit scenario")
    schedule = validate_schedule(json.loads((directory / "schedule.json").read_text()))
    catalogue_path = directory / "tasks.json"
    catalogue_version = (json.loads(catalogue_path.read_text()).get("version")
                         if catalogue_path.exists() else None)
    rows = []
    for index, entry in enumerate(schedule, 1):
        rep, task_id, condition, variant = (entry[k] for k in
                                           ("repetition", "task_id", "condition_id", "variant"))
        execution = directory / trial_name(selection["tasks"].index(task_id) + 1,
                                            variant, task_id, rep, condition)
        task_path = data_path(execution, "task.json")
        task_data = json.loads(task_path.read_text()) if task_path.exists() else {}
        result_path = data_path(execution, "result.json")
        assessment_path = data_path(execution, "assessment.json")
        assessment = json.loads(assessment_path.read_text()) if is_reanalysis and assessment_path.exists() else {}
        if assessment:
            result_path = Path(assessment["original_result"])
            if not result_path.is_file():
                raise FileNotFoundError(f"Original trace needed by reanalysis is missing: {result_path}")
        failure_path = data_path(execution, "infrastructure-error.json")
        result = json.loads(result_path.read_text()) if result_path.exists() else {}
        failure = json.loads(failure_path.read_text()) if failure_path.exists() else {}
        agent, checks = result.get("agent", {}), result.get("checks", {})
        orchestration = orchestration_metadata(agent)
        unfinished = bool(result) and result.get("state") != "completed"
        if assessment:
            checks = assessment["checks"]
        if failure:
            # A reset/physical-infrastructure failure can invalidate a saved
            # result. Preserve its trace, but never export that result as a pass.
            checks = {}
        backend = "reference" if variant == "reference" else config.get("backend", "ollama")
        row = {
            "run_id": directory.name, "execution_id": f"{index:03d}",
            "purpose": selection.get("purpose", "integration" if selection.get("command") == "smoke"
                                     else "development"),
            "backend": backend, "model": "reference" if backend == "reference" else config["model"],
            "model_variant": config.get("model_variant", config.get("model_digest")),
            "quantization": config.get("quantization"),
            "model_size_bytes": config.get("model_size_bytes"),
            "architecture": config.get("architecture", "direct"),
            "planner": config.get("orchestration", {}).get("planner"),
            "orchestration_prompt_version": orchestration.get("prompt_version"),
            "failure_stage": orchestration.get("failure_stage"),
            "failed_phase": orchestration.get("failed_phase"),
            "task_catalogue_version": catalogue_version,
            "reasoning_requested": config.get("reasoning_effort", config.get("thinking")),
            "lmstudio_profile": config.get("lmstudio_profile", LMStudioProfile.NATIVE.value),
            "scenario": selection["scenario"],
            "boptest_case": config.get("case"),
            **{key: config.get(key) for key in (
                "scenario_start", "warmup_seconds", "history_steps", "step_seconds")},
            "request_form": selection.get("request_form", "direct"),
            "task_id": task_id, "variant": variant, "repetition": rep,
            "condition_id": condition, "parameters": task_data.get("parameters"),
            "seed": config["generation"]["seed"] + rep,
            "evaluation_protocol": checks.get("evaluation_protocol", manifest.get("evaluation_protocol")),
            "status": ("infrastructure_error" if failure else "scheduled_unfinished" if unfinished
                       else agent.get("status", "scheduled_unfinished")),
            "seconds": failure.get("seconds", agent.get("seconds")),
            "tool_calls": len(agent.get("steps", [])) if agent else None,
            "retries": agent.get("retries"), "error": failure.get("infrastructure_error", agent.get("error")),
            "result_path": str(result_path.resolve()) if result else None,
            "task_path": str(data_path(execution, "task.json").resolve())
                         if data_path(execution, "task.json").exists() else None,
            "manifest_path": str((directory / "manifest.json").resolve()),
            "assessment_path": str(assessment_path.resolve()) if assessment else None,
            "evaluation_kind": "offline_reanalysis" if is_reanalysis else "original",
            "original_run_id": Path(manifest["original_run"]).name if is_reanalysis else None,
            **token_counts(agent, backend),
        }
        if backend == "lmstudio" and agent.get("generations"):
            observed = any(
                any(choice.get("message", {}).get("reasoning_content")
                    for choice in generation.get("raw_response", {}).get("choices", []))
                or ((generation.get("usage") or {}).get("completion_tokens_details") or {}).get(
                    "reasoning_tokens", 0) > 0
                for generation in agent["generations"])
            row["reasoning_observed"] = bool(observed)
            row["reasoning_override_warning"] = config.get("reasoning_effort") == "none" and observed
        for key in FIELDS:
            if key in checks:
                row[key] = checks[key]
        if failure or not result or unfinished:
            row["pass"] = False
            row["strict_task_pass"] = False
            row["diagnostic_task_correct"] = None
        rows.append(row)
    return rows, {
        "run_id": directory.name, "scheduled": len(schedule),
        "saved_results": sum(row["result_path"] is not None
                             and row["status"] != "scheduled_unfinished" for row in rows),
        "infrastructure_errors": sum(row["status"] == "infrastructure_error" for row in rows),
        "unfinished": sum(row["status"] == "scheduled_unfinished" for row in rows),
        "manifest_path": str((directory / "manifest.json").resolve()),
    }


def export(root, destination):
    rows, index, errors = [], [], []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or not (directory / "manifest.json").exists():
            continue
        try:
            run_rows, entry = collect_run(directory)
            rows.extend(run_rows)
            index.append(entry)
        except (ValueError, OSError, KeyError, TypeError) as error:
            errors.append({"run_id": directory.name, "error": str(error)})
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "index.json").write_text(json.dumps(
        {"runs": index, "read_errors": errors}, indent=2) + "\n")
    with (destination / "executions.csv").open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value) if isinstance(value, (list, dict)) else value
                             for key, value in row.items()})
    (destination / "executions.json").write_text(json.dumps(rows, indent=2) + "\n")
    groups = defaultdict(list)
    dimensions = ("evaluation_kind", "evaluation_protocol", "task_catalogue_version",
                  "purpose", "backend", "model", "model_size_bytes", "reasoning_requested",
                  "lmstudio_profile",
                  "architecture", "planner", "orchestration_prompt_version",
                  "scenario", "boptest_case", "scenario_start", "warmup_seconds",
                  "history_steps", "step_seconds", "request_form", "variant")
    for row in rows:
        groups[tuple(str(row.get(key, "")) for key in dimensions)].append(row)
    lines = [
        "# Descriptive comparison", "",
        "All scheduled executions remain in the denominator. Missing scores are not numerical errors.",
        "Development/integration data; not a publication benchmark. No confidence intervals are inferred.",
        "Physical effects here concern applied inputs, not long-horizon comfort.",
        "CSV retains per-task outcomes and links to original traces. Token counts depend on tokenizer.",
        "", "| " + " | ".join(dimensions) + " | Scheduled | Strict passes | Diagnostic correct | Infra errors | Unfinished |",
        "|" + "---|" * (len(dimensions) + 5),
    ]
    for group, items in sorted(groups.items()):
        counts = [len(items), sum(item.get("pass") is True for item in items),
                  sum(item.get("diagnostic_task_correct") is True for item in items),
                  sum(item["status"] == "infrastructure_error" for item in items),
                  sum(item["status"] == "scheduled_unfinished" for item in items)]
        lines.append("| " + " | ".join((*group, *(str(count) for count in counts))) + " |")
    if errors:
        lines += ["", f"WARNING: {len(errors)} archives could not be read; inspect index.json."]
    (destination / "report.md").write_text("\n".join(lines) + "\n")
    return rows, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows, errors = export(args.results, args.output)
    print(f"Exported {len(rows)} scheduled executions; {len(errors)} read errors: {args.output}")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
