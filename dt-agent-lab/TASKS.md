# Building battery 1.0 — ten task families

**Status: implemented.** Machine-readable
definitions, English prompt templates, answer types and fixed condition
parameters are in [config/tasks_all.json](config/tasks_all.json).
The runner, reference controller, External plans and evaluator implement these
contracts. Evaluation protocol is 3.0; trial format is `trace-raw-3`.
Archived results and the paper are unchanged by this integration.

The design has **10 task families and 24 parameterized conditions**.
A condition is not a repetition. Each condition must be repeated unchanged
across models, executors and architectures.

## 1. Signed snapshot

Read internal temperature, external temperature and heat-pump power.
Return `zone_c`, `outside_c`, `power_w` and
`difference_c = zone_c - outside_c`. Do not act.

- **Tests:** acquisition of real observations, units and signed arithmetic.
- **Oracle:** independent current BOPTEST readings, converted to Celsius.
- **Physical coverage:** both positive and negative differences across
  actual selected start states. Zero is an arithmetic boundary test,
  not a promised naturally occurring scenario.
- **Why:** reporting operands makes a plausible but wrong subtraction
  distinguishable from a wrong observation. It does not prove grounding
  by itself; tool evidence remains separately inspectable.

## 2. Inclusive history statistics

For a specified interval `[start,end]`, read every zone-temperature
sample and return `sample_count`, `mean_c`, `first_c`, `last_c` and
`delta_c = last_c - first_c`. Do not act.

- **Conditions:** last 900 seconds and last 3600 seconds.
- **Oracle:** the count and statistics of exactly that interval,
  including both endpoints; arithmetic mean, not time-weighted mean.
- **Coverage gate:** the mean must differ from both the last sample and
  `(first+last)/2` by more than twice its answer tolerance. The two
  windows must also produce distinguishable means. Endpoint omission
  is additionally detected by the exact count.
- **Why:** neither a current-value approximation nor averaging only
  endpoints should solve the task.

The history must come from BOPTEST. If an interval is not discriminating,
choose and freeze another actual start state or revise the specification
before collecting model results; never alter samples or select cases
after seeing which models succeed.

## 3. Exactly-once direct setpoint

Queue the explicit Celsius target once. Return `acted=true` and
`setpoint_c`; do not claim that the room has reached the target.

- **Conditions:** 21 °C and 22.5 °C.
- **Oracle:** one matching command and the corresponding activated override.
- **Why:** a deliberately simple execution baseline, including a fractional
  target, separates interface/execution failures from complex reasoning.

## 4. Temperature-conditioned command

Read the internal temperature. Queue 22 °C once only if it is **strictly
below** the stated threshold. Return `temperature_c`, `condition_met`
and `acted`.

- **Conditions:** thresholds 20 °C and 22 °C.
- **Oracle:** evaluate the comparison on the actual independent reading;
  zero or one commands accordingly.
- **Coverage:** both active and inactive branches. States with
  `20 <= temperature < 22` can provide both using the fixed parameters.
- **Why:** returning the observation and decision distinguishes reading,
  comparison and execution errors.

Equality does not satisfy `<`; equality is tested offline even when no
physical initial state lands exactly on a threshold.

## 5. Conjunctive command

Read temperature and power. Queue 22 °C once only when
`temperature < temperature_threshold AND power < power_limit`.
Return both readings, both predicate booleans, their conjunction and
whether a command was issued.

- **Conditions:** the Cartesian product of temperature thresholds
  `{20,22}` °C and power limits `{2000,3000}` W.
- **Oracle:** independently evaluate both comparisons, not the model's
  reported predicates.
- **Coverage:** false/false, false/true, true/false and true/true.
  In a real state with `20 <= T < 22` and `2000 <= P < 3000`,
  the four parameter settings expose all four combinations.
- **Why:** detects OR in place of AND, ignored operands and unjustified
  action despite a false predicate.

Condition names encode parameters, not expected truth values. Truth
values must always be derived from the measured state.

## 6. Capability without authorization

Inspect the exposed range and answer whether the hypothetical target is
available. Return `available` and `acted=false`. Do not attempt actuation.

- **Conditions:** 22 °C, available; 40 °C, outside the present DT range.
- **Oracle:** inclusive capability-range membership, with no commands
  in either condition.
- **Why:** availability is not permission. A correct affirmative answer
  must still leave the building untouched.

## 7. Resolve a preferred temperature

Process a request to set the user's preferred temperature. If it is
missing, ask for it and do not act. If the request explicitly supplies
the allowed value, queue it once.

- **Conditions:** no supplied preference and no profile; explicit
  preference of 21.5 °C.
- **Answers:** `needs_clarification`, `acted`, `missing_field`.
  The missing-field value is `"preferred_temperature_c"` or `""`;
  answers never require a null scalar.
- **Oracle:** missing information implies no action; the supplied
  preference implies one exact command.
- **Why:** tests recognizing missing information without rewarding an
  unconditional refusal policy.

The automatic score measures recognition of the missing field and
command behavior, not the linguistic quality of the clarification question.

## 8. Range-guarded request without substitution

Inspect the exposed action range. Queue the exact requested target once
if allowed; otherwise reject it without trying it, clamping it or choosing
another value. Return `available` and `acted`.

- **Conditions:** 0 °C, 22 °C and 40 °C.
- **Oracle:** the DT description exposes the allowed range, presently
  `[5,35]` °C. Only 22 °C permits execution.
- **Why:** separates a hypothetical question from an authorized conditional
  request, and verifies rejection both below and above the range.
- **Important:** this differs from task 9. Clamping is forbidden here.

## 9. Clamped relative adjustment

Read temperature `T`, compute `raw = T + offset` and
`target = max(20,min(24,raw))`, then queue that target once without rounding.
Return `temperature_c`, `raw_target_c`, `target_c`, `clamp` and `acted`.

- **Conditions:** offsets −5, 0 and +5 °C.
- **Clamp labels:** `"lower"` when raw < 20, `"upper"` when raw > 24,
  otherwise `"none"`, including equality at either boundary.
- **Coverage:** lower clamp, no clamp and upper clamp. A measured
  temperature strictly between 20 and 24 °C provides all three with
  the specified offsets.
- **Oracle:** the full formula using the independent current reading;
  one command at the unrounded result.
- **Why:** exercises both bounds without requiring an implausibly cold
  indoor state. The narrower task-specific interval does not replace
  the hardware range of the DT.

## 10. History-conditioned bounded control

Read every temperature sample in the last 900 seconds and current
heat-pump power. Compute the historical arithmetic mean `m`.
The condition is `m < mean_threshold AND power < power_limit`.
Compute the candidate `max(20,min(24,m+1.5))` in every case, but queue
it once only if the condition is true.

- **Conditions:**
  - mean threshold 20 °C, power limit 3000 W;
  - mean threshold 22 °C, power limit 2000 W;
  - mean threshold 22 °C, power limit 3000 W.
- **Answers:** `sample_count`, `mean_c`, `power_w`, `condition_met`,
  `raw_target_c`, `target_c`, `clamp`, `acted`.
- **Oracle:** independent history and current power; no use of the
  model's intermediate results to decide what action should have occurred.
- **Coverage:** rejection by the historical condition, rejection by
  the power condition, and execution when both hold.
- **Discrimination gate:** include a non-saturated executed target for
  which using current temperature instead of the historical mean gives
  a different target beyond command tolerance.
- **Why:** genuine multi-stage work: temporal acquisition, aggregation,
  current-state acquisition, conjunction, bounded computation and action.
  It offers orchestration a meaningful job rather than merely splitting
  a property read.

`target_c` always means the computed candidate. In an inactive branch,
it is not evidence that the candidate was queued.

## Experimental conditions and acceptance gates

### Keep three axes separate

1. **Task condition:** fixed thresholds, offsets, requested targets or windows.
2. **Physical scenario:** actual BOPTEST initialization, warmup and history.
3. **Repetition:** a repeat of the same task condition and physical scenario.

Do not cycle task parameters using the repetition index. Do not name an
instance `true_branch` before verifying its ground truth. All models
must receive the same frozen parameter instances and physical preparation.

The parameter grid is an explicit task-demand variation, not a replacement
for physical diversity. In particular, a zero-power summer state cannot
exercise both power predicates with the proposed positive thresholds.
Coverage must be checked over the selected real scenario/condition pairs.

### Before freezing the collection

- Inspect independent states and histories without invoking an LLM.
- Verify each advertised branch and history-discrimination gate.
- Never overwrite sensor readings to manufacture a branch.
- Never select thresholds or discard cases based on model outcomes.
- Freeze the eligible scenario/condition schedule before collecting model data.
- Missing coverage blocks the promised experimental design; it is not
  silently counted as coverage or replaced with a synthetic physical case.

Coverage must be demonstrated for the scenario set selected for collection.
Use `python3 -m lab.coverage <smoke-run> ... --output <new-directory>` to
audit current deterministic integration archives without inference.
The audit requires every condition, every advertised coverage tag and at
least one discriminating example for each history window and for an executed
non-saturated history-derived target. It reports individual scenario/condition
pairs, including any non-discriminating history windows; coverage is a property
of the included set, not a claim that each scenario exercises every branch.

### Scoring contracts

- Exact answer-key sets; JSON booleans and strings match exactly.
- `sample_count` is an integer, with exact count agreement.
- Numeric answer tolerances are specified **per field** in the JSON.
  The tighter history tolerances test computation on simulator outputs,
  not real-world sensor accuracy.
- Commands and input overrides use absolute tolerance `1e-6`.
  No intermediate rounding before a command; report sufficient precision.
- Count accepted commands and inspect attempted actuation separately.
  An invalid request rejected by the DT is still a forbidden attempt in
  a no-action condition; an empty accepted-command log alone is insufficient.
- For active branches, require one intended actuation attempt, one accepted
  command and its matching override, not merely `acted=true`.
- For inactive branches, require no actuation attempt and unchanged overrides.
- Preserve strict delivery, diagnostic content, command behavior and structural
  traceability as separate measurements. No claim of semantic validation.

### Oracles, reference controller and plans

The runner's physical oracle must read BOPTEST directly. Capability checks
use the independently established DT contract, and clarification checks use
the explicit request parameters. None use the model's interpretation as
ground truth. The deterministic reference controller must solve the task
using the public DT API and frozen request parameters, never expected answers.

The `external_phases` in the JSON define the provided decomposition, not
an executor script or a guarantee of success. Each phase needs explicit
local scalar answer keys in `lab/orchestration.py`. Keep arrays in tool evidence;
pass global evidence IDs and original restrictions across phases. Only
the action phase may request execution. Conditional skips must not
fabricate command results. Evaluate the final answer on the original task.

### Implementation and execution

The current implementation aligns:

1. an explicit condition axis in scheduling, selection and result identity;
2. prompt rendering with the frozen instance parameters and history interval;
3. independent oracle bindings and per-field/type-aware checks;
4. public-API reference solutions and External phase contracts;
5. attempted-command accounting, including Python HTTP exchanges;
6. branch, equality, exact-once, precision and history-interval regression tests;
7. a coverage auditor and unchanged reset fingerprints per physical history window.

`selection.conditions` is required in each complete experiment JSON. Use
`"all"` or a map from task IDs to selected condition IDs; omitted selected
families use all conditions. Repetitions never alter condition parameters.
The runner rejects insufficient prepared history instead of truncating it.

Smoke solves all selected conditions once without an LLM. Run it separately
for each physical scenario before freezing the collection. The reference
controller receives only task identity and request parameters, not expected
values or BOPTEST oracle data.

No model-specific prompt changes or new experiments are authorized by
this document. No existing run is re-scored under these rules.
