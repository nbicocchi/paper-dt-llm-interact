# LLM–Digital Twin interaction paper

English IEEE conference manuscript. Source: `main.tex`; PDF: `main.pdf`.
Auxiliary compilation files remain in `build/`.
The current manuscript describes **768 complete Direct trials**, four models,
four executors, 24 fixed conditions in ten task families, and two repetitions.
It does not report the earlier 720-trial orchestration study.

```bash
cd paper
make
```

Requires TeX Live with IEEEtran, BibTeX, TikZ, booktabs, tabularx,
microtype and latexmk. Figures are vector TikZ sources; no image-generation
service or plotting dependency is needed. Build output is excluded from Git.

## Reproduce the campaign tables and two plots

```bash
python3 scripts/summarize_campaign.py
make
```

The script reads the four archives in `../dt-agent-lab/results/`, verifies
192 unique completed trials per model against schedules and summaries, and
generates `tables/campaign_*.tex` and `figures/campaign_*.tex`.
It prints summary input hashes. It does not modify results or recompute scores.
Use `--results /path/to/results` for another archive location.
The heatmap and terminal-status table preserve all four executor modes;
only the two repetitions and conditions within a task family are combined.

`sections/tasks.tex` motivates the ten families near the beginning of the
paper. Results and discussion distinguish task success, delivery, structural
traceability and actuation. Earlier unused figure/table sources are not inputs
to the current manuscript.

See `ARTIFACTS.md` for provenance. Before submission, independently document
remote inference hardware/runtime and model-weight hashes, decide how to
release the archives, and confirm the author list and contact information.
One physical scenario and two repetitions limit generalization.
