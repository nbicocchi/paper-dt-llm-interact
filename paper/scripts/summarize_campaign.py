"""Reproduce paper tables and TikZ plots from archived scores, without rescoring."""
import argparse
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path

PAPER = Path(__file__).resolve().parents[1]
MODELS = [
    ("gemma4-12b", "Gemma"),
    ("qwen3-14b", "Qwen"),
    ("ministral3-14b-instruct", "Ministral"),
    ("nemotron-nano-12b-v2", "Nemotron"),
]
VARIANTS = ["code", "tools", "claims", "validated"]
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=PAPER.parent / "dt-agent-lab/results")
    args = parser.parse_args()
    data, inputs = {}, {}
    common_schedule = None
    for key, name in MODELS:
        directory = args.results / f"building-{key}"
        rows = json.loads((directory / "summary.json").read_text())
        schedule = json.loads((directory / "schedule.json").read_text())
        manifest = json.loads((directory / "manifest.json").read_text())
        raw = [json.loads(p.read_text()) for p in directory.glob("*/raw/result.json")]
        assert len(rows) == len(schedule) == len(raw) == 192, name
        identities = set(map(identity, schedule))
        assert len(identities) == 192
        assert set(map(identity, rows)) == set(map(identity, raw)) == identities
        assert all(r.get("state") == "completed" for r in raw)
        assert not any(r.get("infrastructure_error") for r in rows)
        raw_by_id = {identity(r): r for r in raw}
        assert all(r["checks"] == raw_by_id[identity(r)]["checks"] for r in rows)
        assert json.loads((directory / "cleanup.json").read_text())["stop_response"] == "OK"
        assert manifest["evaluation_protocol"] == "3.0"
        assert manifest["config"]["architecture"] == "direct"
        if common_schedule is None:
            common_schedule = identities
        assert identities == common_schedule
        for variant in VARIANTS:
            assert sum(r["variant"] == variant for r in rows) == 48
        inputs[name] = hashlib.sha256((directory / "summary.json").read_bytes()).hexdigest()
        data[name] = rows

    success, status, assurance = [], [], []
    for _, name in MODELS:
        rows = data[name]
        cells = []
        for variant in VARIANTS:
            subset = [r for r in rows if r["variant"] == variant]
            cells.append(f"{passed(subset)}/48")
            counts = Counter(r["agent_status"] for r in subset)
            status.append([name, rf"\{variant}",
                           *[counts[s] for s in ("delivered", "invalid_format", "blocked", "turn_limit")]])
            if variant in ("claims", "validated"):
                delivered = [r for r in subset if r["checks"]["response_delivered"]]
                traceable = sum(r["checks"].get("traceability_valid") is True for r in delivered)
                assurance.append([name, rf"\{variant}", len(delivered), passed(delivered),
                                  traceable, counts["blocked"]])
        success.append([name, *cells, f"{passed(rows)}/192",
                        percentage(passed(rows), 192)])

    (PAPER / "tables/campaign_success.tex").write_text(table(
        "Strict task success by model and executor. Each executor has 48 trials; "
        "the total pools the four executors only for a descriptive model summary.",
        "tab:success", "lrrrrrr",
        ["Model", r"\code", r"\tools", r"\claims", r"\validated", "Total", r"\%"],
        success, wide=True))
    (PAPER / "tables/campaign_status.tex").write_text(table(
        "Terminal agent status, separated by model and executor (48 trials per row). "
        "Delivery does not imply task correctness.",
        "tab:status", "llrrrr",
        ["Model", "Executor", "Delivered", "Invalid format", "Blocked", "Turn limit"],
        status, wide=True))
    (PAPER / "tables/campaign_assurance.tex").write_text(table(
        "Delivery and structural traceability (48 trials per row). Correct and traceable "
        "counts refer to delivered responses; they are distinct properties.",
        "tab:assurance", "llrrrr",
        ["Model", "Executor", "Delivered", "Correct", "Traceable", "Blocked"],
        assurance, wide=True))

    colors = ["blue!75!black", "orange!85!black", "teal!80!black", "purple!75!black"]
    lines = [r"\begin{figure}[t]", r"\centering",
             r"\resizebox{\columnwidth}{!}{%",
             r"\begin{tikzpicture}[x=1cm,y=0.045cm,font=\scriptsize]"]
    for tick in range(0, 101, 20):
        lines += [rf"\draw[gray!25] (0,{tick}) -- (7.2,{tick});",
                  rf"\node[anchor=east] at (-0.08,{tick}) {{{tick}}};"]
    for i, (_, name) in enumerate(MODELS):
        for j, variant in enumerate(VARIANTS):
            subset = [r for r in data[name] if r["variant"] == variant]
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
              r"\caption{Strict success by model and executor, over 48 trials per bar. "
              r"Typed tools and structural gating do not yield a uniform improvement.}",
              r"\label{fig:campaign_success}", r"\end{figure}", ""]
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
              r"and two repetitions; darker cells indicate higher success rates.}",
              r"\label{fig:campaign_tasks}", r"\end{figure*}", ""]
    (PAPER / "figures/campaign_tasks.tex").write_text("\n".join(lines))
    print(json.dumps({"summary_sha256": inputs,
                      "strict_success": {name: passed(rows) for name, rows in data.items()}}, indent=2))


if __name__ == "__main__":
    main()
