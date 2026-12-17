"""Reproduce paper tables and TikZ plots from archived scores, without rescoring."""
import argparse
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
import hashlib
from itertools import product
import json
from pathlib import Path
from statistics import mean
from zipfile import Path as ZipPath, ZipFile

PAPER = Path(__file__).resolve().parents[1]
CAMPAIGN = "campaign-six-20261216T234424Z"
MODELS = [
    ("gemma4-12b", "Gemma"),
    ("qwen3.5-9b", "Qwen3.5"),
    ("qwen3-14b", "Qwen3"),
    ("nemotron-nano-12b-v2", "Nemotron"),
    ("ministral3-14b-instruct", "Ministral"),
    ("mistral-nemo-instruct-2407", "Nemo"),
]
VARIANTS = ["code", "tools", "claims", "validated"]
STATUSES = ("delivered", "invalid_format", "blocked", "turn_limit", "runtime_error")
CONDITIONS = 24
REPETITIONS = 3
PER_EXECUTOR = CONDITIONS * REPETITIONS
PER_MODEL = PER_EXECUTOR * len(VARIANTS)
TASKS = [
    ("signed_snapshot", "Signed snapshot"),
    ("history_statistics", "History statistics"),
    ("exact_setpoint", "Exact setpoint"),
    ("temperature_condition", "Temperature condition"),
    ("conjunctive_condition", "Conjunctive condition"),
    ("capability_without_action", "Capability, no action"),
    ("preference_resolution", "Preference resolution"),
    ("range_guard", "Range guard"),
    ("clamped_adjustment", "Clamped adjustment"),
    ("history_conditioned_control", "History-based control"),
]


def identity(row):
    return tuple(row[k] for k in ("task_id", "condition_id", "variant", "repetition"))


def passed(rows):
    return sum(row["checks"]["pass"] is True for row in rows)


def percentage(successes, total):
    value = Decimal(100) * successes / total
    return str(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def table(caption, label, columns, header, rows, wide=False):
    env = "table*" if wide else "table"
    return "\n".join([
        rf"\begin{{{env}}}[t]", r"\centering", r"\small",
        rf"\caption{{{caption}}}", rf"\label{{{label}}}",
        rf"\begin{{tabular}}{{@{{}}{columns}@{{}}}}", r"\toprule",
        " & ".join(header) + r" \\", r"\midrule",
        *[" & ".join(map(str, row)) + r" \\" for row in rows],
        r"\bottomrule", r"\end{tabular}", rf"\end{{{env}}}", "",
    ])


def load_campaign(root):
    data, inputs = {}, {}
    common_schedule = None
    blocked_commands = Counter()
    for key, name in MODELS:
        directory = root / f"experiment-building-{key}"
        summary = (directory / "summary.json").read_bytes()
        rows = json.loads(summary)
        schedule = json.loads((directory / "schedule.json").read_text())
        manifest = json.loads((directory / "manifest.json").read_text())
        catalogue = json.loads((directory / "tasks.json").read_text())
        conditions = [(task["id"], condition["id"])
                      for task in catalogue["cases"] for condition in task["conditions"]]
        assert len(conditions) == CONDITIONS, name
        assert {task for task, _ in conditions} == {f"building.{task}" for task, _ in TASKS}
        expected = [(task, condition, variant, rep)
                    for rep, (task, condition), variant in product(
                        range(REPETITIONS), conditions, VARIANTS)]
        assert list(map(identity, schedule)) == expected, name
        if common_schedule is None:
            common_schedule = expected
        assert expected == common_schedule, name

        # Match every archived score and terminal outcome to its raw trial.
        paths = (trial / "raw" / "result.json" for trial in directory.iterdir())
        raw = [json.loads(path.read_text()) for path in paths if path.is_file()]
        assert len(rows) == len(raw) == PER_MODEL, name
        assert set(map(identity, rows)) == set(map(identity, raw)) == set(expected), name
        assert not any(r.get("infrastructure_error") for r in rows)
        raw_by_id = {identity(r): r for r in raw}
        for row in rows:
            trial = raw_by_id[identity(row)]
            agent = trial["agent"]
            assert trial["state"] == "completed"
            assert row["checks"] == trial["checks"]
            assert row["agent_status"] == agent["status"] in STATUSES
            assert row["seconds"] == agent["seconds"]
            assert row["checks"]["response_delivered"] == (agent["status"] == "delivered")
            if row["variant"] == "validated" and agent["status"] == "blocked":
                blocked_commands.update(command_mismatch(trial))
        assert json.loads((directory / "cleanup.json").read_text())["stop_response"] == "OK"
        assert manifest["evaluation_protocol"] == "3.0"
        assert manifest["config"]["architecture"] == "direct"
        assert manifest["execution_policy"]["model_session_scope"] == "run"
        inputs[name] = hashlib.sha256(summary).hexdigest()
        data[name] = rows
    return data, inputs, blocked_commands


def command_mismatch(trial):
    checks = trial["checks"]
    if checks["accepted_actions_correct"]:
        return []
    if not checks["expected_actions"]:
        return ["unexpected"]
    if not trial["actions"]:
        return ["omitted"]
    return ["wrong_or_extra"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path,
                        default=PAPER.parent / "dt-agent-lab/results" / f"{CAMPAIGN}.zip",
                        help="campaign ZIP or extracted campaign directory")
    args = parser.parse_args()
    if args.results.is_dir():
        data, inputs, blocked_commands = load_campaign(args.results)
    else:
        with ZipFile(args.results) as archive:
            data, inputs, blocked_commands = load_campaign(ZipPath(archive) / args.results.stem)

    write_tables(data)
    write_figures(data)
    print(json.dumps({"summary_sha256": inputs,
                      "strict_success": {name: passed(rows) for name, rows in data.items()},
                      "blocked_command_mismatches": blocked_commands}, indent=2))


def trials_for(rows, variant):
    return [row for row in rows if row["variant"] == variant]


def write_tables(data):
    success, status = [], []
    pooled = [row for rows in data.values() for row in rows]
    best_by_variant = {variant: max(passed(trials_for(rows, variant)) for rows in data.values())
                       for variant in VARIANTS}
    best_total = max(map(passed, data.values()))
    for name, rows in [*data.items(), ("Total", pooled)]:
        cells = []
        for variant in VARIANTS:
            subset = trials_for(rows, variant)
            wins = passed(subset)
            cell = f"{wins}/{len(subset)}"
            if name != "Total" and wins == best_by_variant[variant]:
                cell = rf"\textbf{{{cell}}}"
            cells.append(cell)
            if name == "Total":
                continue
            counts = Counter(r["agent_status"] for r in subset)
            duration = mean(r["seconds"] for r in subset)
            status.append([name, rf"\{variant}", *[counts[s] for s in STATUSES], f"{duration:.1f}"])
        wins = passed(rows)
        total, rate = f"{wins}/{len(rows)}", percentage(wins, len(rows))
        if name != "Total" and wins == best_total:
            total, rate = rf"\textbf{{{total}}}", rf"\textbf{{{rate}}}"
        success.append([name, *cells, total, rate])

    (PAPER / "tables/campaign_success.tex").write_text(table(
        f"Strict task success by model and executor ({PER_EXECUTOR} trials per pair). "
        "Bold marks the best model result in each column. Pooled totals are descriptive.",
        "tab:success", "lrrrrrr",
        ["Model", r"\code", r"\tools", r"\claims", r"\validated", "Total", r"\%"],
        success, wide=True))
    (PAPER / "tables/campaign_status.tex").write_text(table(
        f"Terminal agent status and mean agent-loop duration ({PER_EXECUTOR} trials per row).",
        "tab:status", "llrrrrrr",
        ["Model", "Executor", "Delivered", "Invalid format", "Blocked", "Turn limit",
         "Runtime error", "Mean (s)"],
        status, wide=True))


def write_figures(data):
    colors = ["blue!75!black", "orange!85!black", "teal!80!black", "purple!75!black"]
    width = len(MODELS) * 1.8
    lines = [r"\begin{figure*}[t]", r"\centering",
              r"\resizebox{0.78\textwidth}{!}{%",
              r"\begin{tikzpicture}[x=1cm,y=0.045cm,font=\scriptsize]"]
    for tick in range(0, 101, 20):
        lines += [rf"\draw[gray!25] (0,{tick}) -- ({width:.1f},{tick});",
                  rf"\node[anchor=east] at (-0.08,{tick}) {{{tick}}};"]
    for i, (_, name) in enumerate(MODELS):
        for j, variant in enumerate(VARIANTS):
            subset = trials_for(data[name], variant)
            value = 100 * passed(subset) / len(subset)
            x = i * 1.8 + j * 0.35 + 0.18
            lines += [rf"\fill[{colors[j]}] ({x:.2f},0) rectangle ({x+0.29:.2f},{value:.3f});",
                      rf"\node[rotate=90,anchor=west,font=\tiny] at ({x+0.145:.3f},{value+1:.3f}) {{{percentage(passed(subset), len(subset))}}};"]
        lines.append(rf"\node[anchor=north] at ({i*1.8+0.85:.2f},-3) {{{name}}};")
    for j, variant in enumerate(VARIANTS):
        x = j * 1.8
        lines += [rf"\fill[{colors[j]}] ({x},-17) rectangle ({x+0.2},-13);",
                  rf"\node[anchor=west] at ({x+0.27},-15) {{\{variant}}};"]
    lines += [r"\node[rotate=90] at (-0.65,50) {Strict success (\%)};",
              r"\end{tikzpicture}}",
              rf"\caption{{Strict success by model and executor ({PER_EXECUTOR} trials per bar).}}",
              r"\label{fig:campaign_success}", r"\end{figure*}", ""]
    (PAPER / "figures/campaign_success.tex").write_text("\n".join(lines))

    lines = [r"\begin{figure*}[t]", r"\centering",
             r"\resizebox{0.98\textwidth}{!}{%",
             r"\begin{tikzpicture}[x=0.66cm,y=0.49cm,font=\scriptsize]"]
    for m, (_, name) in enumerate(MODELS):
        start = m * 4.5
        lines.append(rf"\node[font=\small\bfseries] at ({start+2},1.6) {{{name}}};")
        for j, variant in enumerate(VARIANTS):
            x = start + j
            lines.append(rf"\node at ({x+0.5},0.65) {{{['C','T','Cl','V'][j]}}};")
            for t, (task, _) in enumerate(TASKS):
                subset = [r for r in data[name] if r["variant"] == variant
                          and r["task_id"] == f"building.{task}"]
                n = len(subset)
                ok = passed(subset)
                shade = 10 + round(75 * ok / n)
                y = -t
                lines += [rf"\fill[blue!{shade}!white] ({x},{y}) rectangle ({x+1},{y-1});",
                          rf"\draw[white] ({x},{y}) rectangle ({x+1},{y-1});",
                          rf"\node[text={'white' if shade >= 60 else 'black'}] at ({x+0.5},{y-0.5}) {{{ok}/{n}}};"]
    for t, (_, label) in enumerate(TASKS):
        lines.append(rf"\node[anchor=east] at (-0.15,{-t-0.5}) {{{label}}};")
    lines += [r"\end{tikzpicture}}",
              r"\caption{Family-level success without pooling executors. C: \code; T: \tools; "
              r"Cl: \claims; V: \validated. Cells show successes/trials across fixed conditions "
              r"and three repetitions; darker cells indicate higher success rates.}",
              r"\label{fig:campaign_tasks}", r"\end{figure*}", ""]
    (PAPER / "figures/campaign_tasks.tex").write_text("\n".join(lines))


if __name__ == "__main__":
    main()
