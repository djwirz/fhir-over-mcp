# 16. Observation items copy the period, the absent reason, notes, device and issued

Date: 2026-12-06
Status: Accepted

## Context
Respiratory view summarises late-sync's adherence record through these tools. late-sync writes one Observation per patient, role and day: `effectivePeriod` (the local day), a status (`final`, `preliminary`, `registered`), `dataAbsentReason` when nothing proves the day, `valueQuantity` with a `>=` comparator when a count is only "at least", `note`, a `device` reference, `issued`, and `valueInteger` components. `ObservationItem` copied `effectiveDateTime` only, so an agent could not tell which day an item was for, or why a day had no value; an unknown day looked like an empty one. That breaks invariant 5 (honest empty) in spirit and leaves invariant 4 (grounded) with nothing to copy from.

## Options considered
1. **Copy the missing fields as they are recorded.** Additive; null when the resource lacks them.
2. **Tool for late-sync only.** A second observation shape for one data source, and the eval's cohort would never exercise it.
3. **Derive a "day" or an "unknown" flag in the server.** Breaks invariant 4: values are copied, never computed.

## Decision
Option 1. `ObservationItem` gains `effective_period` (`start`, `end` strings as recorded), `data_absent_reason` (a concept), `notes` (the `note[].text` strings, null when there are none), `device_ref` and `issued`. `Component` gains `value_integer`. Nothing is parsed, converted or interpreted; the tool description says that an item with no value and a reason is unknown, not zero, and that a `>=` comparator and a status are the record's own. The `date_from`/`date_to` descriptions say a period counts if it overlaps (HAPI's `date` search on a period).

## Why
The record already says everything needed; the tools were dropping it. Copying keeps the server task-shaped and read-only ([ADR 0002](0002-read-only-task-shaped-grounded-tools.md)), and leaves the interpretation to the agent's prompt and the evals.

## Consequences
- Items from existing sources have the new fields as null; no existing field changes.
- Tool descriptions changed, so by CLAUDE.md a paid before/after eval run is due before this is relied on; it is pending Dan's go-ahead (see the PR). The free oracle and null runs are unchanged (55 of 55, and 10 of 55).
- Saved trajectories from before this change have items without the new fields.
- A list of 91 days for one role is 2 pages of 50, under the default cap of 5; both roles together are 4. A longer window or more codes would hit the cap and say `truncated`.
- Time zones: `effective_period` keeps the offsets recorded; `date_from`/`date_to` are bare dates matched by the FHIR server.
