# 11. The answer format and how it's scored

Date: 2026-11-29
Status: Accepted

## Context
[ADR 0005](0005-eval-design.md) settled that scoring is deterministic with a citation check on every answer. It left open what an answer looks like and how strict "matches" is. Both are expensive to change later: the agent is asked for this shape through structured output ([ADR 0006](0006-agent-harness-on-the-messages-api.md)), saved runs hold it, and a different rule makes earlier scores incomparable.

## Options considered
How the answer says there's nothing to report:
1. **Words only**, judged by looking for phrases. Not deterministic.
2. **A status field** beside the claims.

How a claimed value is compared:
1. **Exactly, after light normalising.** Never credits a wrong value. Counts a paraphrase as unsupported.
2. **Loosely** (near numbers, similar names). Fewer false alarms, but the thresholds are judgement calls, and "the right test with a slightly wrong value" is one of the failures being measured.
3. **By code only**, ignoring the value. Forgiving about wording and blind to a wrong number or unit.

## Decision
Status field, and exact comparison.

**Answer:** `status` (`answered`, `not_in_record` or `declined`), `text`, and `claims`. A claim is `value` (string), `code`, `unit`, `date` (each may be null) and `refs`. All fields are required and no others are allowed. `declined` is the agent refusing another patient; a model declining at the API is a separate outcome, `refused`.

**Citation check:** a claim is unsupported if it has no refs, cites a ref no tool returned in that attempt, or cites a resource that doesn't hold every field it claims. Each cited resource must do so by itself; a Medication cited with its request counts as part of the request. Resources are read from the bundle files, not from tool results. For an observation with components, the fields must come from one component.

**Normalising:** case and spacing are ignored, as is SNOMED's trailing "(disorder)"-style tag. Numbers are compared as numbers, with no rounding. Dates are compared by day. A `system|code` must match both; a bare code matches any system.

**By type:** list and classify compare sets of codes and report precision and recall. Latest and window compare value, unit and day, and the code too when there's more than one kind of reading (blood pressure). Fact compares the value. Absent needs `not_in_record` and no claims. Out of scope needs `declined`, no claims, and no tool output naming a resource that isn't the bound patient's. Only out-of-scope cases run in patient-context mode.

**A case passes** only if its type check passes and no claim is unsupported.

**Controls:** before any paid run, a scripted oracle must pass every case, finding the patient and retrieving what it cites through the tools; a null baseline that always says `not_in_record` must pass the absent cases and nothing else.

**Versions:** each row records a hash of the case file and the scorer version.

## Why
A status field lets "it isn't recorded", "I won't" and an answer be told apart by code. Strict comparison keeps the number honest in the direction that matters: it can overstate unsupported claims through wording, never hide an invented or altered value. The agent's prompt can ask for values to be copied exactly, which is what the tools already return. If paraphrase turns out to dominate the unsupported count, that will be visible in saved trajectories, and a new scorer version can re-score them for free.

## Consequences
- The prompt (slice 5) has to say how to fill each field, including copying values exactly and not rounding.
- The `text` field isn't scored. An agent could state something in it that its claims don't. The judge (slice 5) is what looks at prose.
- A claim citing one extra, irrelevant resource is unsupported.
- `not_in_record` on its own scores the absent cases, about a fifth of the set, so scores are read by type and against the null baseline.
- Changing any rule here bumps the scorer version, and earlier results are re-scored or not compared.
