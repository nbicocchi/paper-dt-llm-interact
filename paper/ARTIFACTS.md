# Experiment provenance and evidence

The current paper uses four **complete** Direct archives in
`../dt-agent-lab/results/`. Each contains 192 trials: 24 fixed conditions,
four executors and two repetitions on the `configured` scenario.
Earlier interrupted collections and the previous 720-trial study are not pooled.

## Inputs

| Archive | Manifest creation (UTC) | Strict successes |
|---|---|---:|
| `building-gemma4-12b` | 2026-11-29 22:40:48 | 138/192 |
| `building-qwen3-14b` | 2026-11-30 22:45:24 | 83/192 |
| `building-ministral3-14b-instruct` | 2026-12-01 00:19:46 | 46/192 |
| `building-nemotron-nano-12b-v2` | 2026-12-01 02:09:38 | 72/192 |

SHA-256 of each original `summary.json`:

```text
Gemma     9f040fde4cac6b99e7bc5af516129ff7b7944582ac2fe330630992e394795453
Qwen      52cb22dd1a3f5c13b5526e2ade91942804f1ee49dffa03121d65cbdf8b81b5d4
Ministral 0cad753a62e1d7e4e12e223762660bf2a568fcdadbd472bf4436224e385113e8
Nemotron  cba43a0f921a6436492cb19818c698ebc7511c83ce79e9cf548ec99cb5c80a7c
```

All 768 raw results have `state: completed`; schedules, summaries and raw
trial identities agree. No runner-level infrastructure error is recorded.
All four final BOPTEST cleanup responses are `OK`.

## Protocol and physical artifacts

Evaluation protocol: `3.0`; task catalogue: `building-battery-1.0`;
scenario catalogue: `building-scenarios-1.0`; trial format: `trace-raw-3`.
Inference requests reasoning `none`, temperature zero, seeds 42/43,
8192 context tokens and 2048 output tokens per generation.

All four manifests record BOPTEST `1.0.0-dev`, checkout
`e25894864610548f3f1b3be517f73efb83752b22`, with identical:

- WLDT JAR SHA-256:
  `e01c9235a8c2de4e9bde283719d07637618e27d30b8090b23d04edf4c405242a`.
- Building FMU SHA-256:
  `674b9500c1c89fdbec64f2c053af8ddcd06afebe63bd7c1b7fc708692a11863e`.

Source snapshots and software metadata remain in each run, separately
from versioned manuscript sources.

## Model installation pins

| Model key | Quantization | Bytes |
|---|---|---:|
| `google/gemma-4-12b-qat` | Q4_0 | 7151067268 |
| `qwen/qwen3-14b` | Q4_K_M | 9001931568 |
| `ministral-3-14b-instruct-2512` | Q4_K_M | 9117121120 |
| `nvidia_nvidia-nemotron-nano-12b-v2` | Q4_K_S | 7207695872 |

Gemma and Qwen additionally pin exposed variants. The server omits
`selected_variant` for Ministral and Nemotron; their archived configurations
explicitly allow only its absence while checking key, size and quantization.
These are metadata pins, not hashes of model weights. Requested reasoning
does not establish the model's internal behavior; Ministral exposes no
reasoning-capability metadata.

## Reproduction and missing provenance

From `paper/`, run `python3 scripts/summarize_campaign.py`, then `make`.
The script verifies archive completeness, aggregates the original scores,
and regenerates the campaign tables and two TikZ charts without starting
inference or BOPTEST. It never rewrites trial files.

Inference-host hardware and exact remote runtime were not independently
documented. Runner-host GPU/Java metadata must not be presented as inference
provenance. Weight hashes and a public archive release remain outstanding.
