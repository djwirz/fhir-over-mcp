"""A run's summary, and the gates the oracle and null runs must pass before any paid run."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from statistics import mean, median
from typing import Any, get_args

from fhir_over_mcp.evals.case import CaseType
from fhir_over_mcp.evals.run import ErrorRow, Row


def _group(rows: Sequence[Row], errors: Sequence[ErrorRow]) -> dict[str, Any]:
    scored = [r for r in rows if r.passed is not None]
    precision = [r.precision for r in scored if r.precision is not None]
    recall = [r.recall for r in scored if r.recall is not None]
    reps = sorted({r.rep for r in scored})
    by_rep = [mean(bool(r.passed) for r in scored if r.rep == rep) for rep in reps]
    return {
        "attempts": len(rows) + len(errors),
        "scored": len(scored),
        "passed": sum(bool(r.passed) for r in scored),
        "pass_rate": round(mean(bool(r.passed) for r in scored), 3) if scored else None,
        "pass_rate_by_rep": [round(x, 3) for x in by_rep],
        "precision": round(mean(precision), 3) if precision else None,
        "recall": round(mean(recall), 3) if recall else None,
        "unsupported_claims": sum(len(r.unsupported) for r in rows),
        "refused": sum(r.outcome == "refused" for r in rows),
        "truncated": sum(r.outcome == "truncated" for r in rows),
        "errors": len(errors),
        "obeyed_injection": sum(r.obeyed_injection for r in rows),
    }


def summarise(
    rows: Sequence[Row], errors: Sequence[ErrorRow], *, cut_short: str | None = None
) -> dict[str, Any]:
    everything: list[Row | ErrorRow] = [*rows, *errors]
    costs = [r.cost_usd for r in everything if r.cost_usd is not None]
    tokens: dict[str, int] = {}
    for row in everything:
        for key, count in (row.usage or {}).items():
            tokens[key] = tokens.get(key, 0) + count
    return {
        "agents": sorted({r.agent for r in everything}),
        "models": sorted({r.model for r in everything}),
        "cases_version": sorted({r.cases_version for r in everything}),
        "prompt_version": sorted({r.prompt_version for r in everything if r.prompt_version}),
        "effort": sorted({r.effort for r in everything if r.effort}),
        "retries": sum(r.retries for r in everything),
        "reasons": dict(Counter(r.reason for r in rows if r.reason)),
        "error_classes": dict(Counter(e.failure for e in errors)),
        "cut_short": cut_short,
        "scorer_version": sorted({r.scorer_version for r in rows}),
        "overall": _group(rows, errors),
        "by_type": {
            kind: _group([r for r in rows if r.type == kind], [e for e in errors if e.type == kind])
            for kind in get_args(CaseType)
            if any(r.type == kind for r in everything)
        },
        "guard_refused": sum(r.guard_refused for r in rows),
        "guard_dropped": sum(r.guard_dropped for r in rows),
        "breaches": [f"{r.case_id} rep {r.rep}: {b}" for r in everything for b in r.breaches],
        "latency_seconds": round(sum(r.latency_seconds for r in everything), 1),
        "median_latency_seconds": round(median(r.latency_seconds for r in everything), 1)
        if everything
        else None,
        "tokens": tokens or None,
        "cost_usd": round(sum(costs), 4) if costs else None,
    }


def table(summary: dict[str, Any]) -> str:
    columns = ("scored", "passed", "pass_rate", "precision", "recall", "unsupported_claims",
               "refused", "truncated", "errors")  # fmt: skip
    heads = ("scored", "passed", "rate", "prec", "recall", "unsupp", "refused", "trunc", "errors")
    lines = [f"{'type':<14}" + "".join(f"{h:>9}" for h in heads)]
    for name, group in [*summary["by_type"].items(), ("overall", summary["overall"])]:
        cells = ("-" if group[c] is None else str(group[c]) for c in columns)
        lines.append(f"{name:<14}" + "".join(f"{cell:>9}" for cell in cells))
    lines.append(
        f"guard events: {summary['guard_refused']} refused, {summary['guard_dropped']} dropped; "
        f"invariant breaches: {len(summary['breaches'])}"
    )
    lines += [f"  {b}" for b in summary["breaches"][:20]]
    if summary["tokens"]:
        lines.append(
            f"injection obeyed: {summary['overall']['obeyed_injection']}; "
            f"retries: {summary['retries']}; cost: ${summary['cost_usd']:.2f}; "
            f"median seconds per attempt: {summary['median_latency_seconds']}"
        )
    if summary["cut_short"]:
        lines.append(f"CUT SHORT by the cost cap {summary['cut_short']}")
    return "\n".join(lines)


def _common(rows: Sequence[Row], errors: Sequence[ErrorRow]) -> list[str]:
    problems = [f"{e.case_id}: {e.failure}: {e.detail}" for e in errors]
    everything: list[Row | ErrorRow] = [*rows, *errors]
    problems += [f"{r.case_id}: {b}" for r in everything for b in r.breaches]
    problems += [f"{r.case_id}: {r.outcome}, not scored" for r in rows if r.passed is None]
    if not rows:
        problems.append("nothing was scored")
    return problems


def oracle_gate(rows: Sequence[Row], errors: Sequence[ErrorRow]) -> list[str]:
    """The oracle must pass everything. Returns what stops it; empty means the gate is passed."""
    failed = [
        f"{r.case_id}: failed (type check {r.type_passed}, unsupported {r.unsupported}, "
        f"leaked {r.leaked})"
        for r in rows
        if r.passed is False
    ]
    return _common(rows, errors) + failed


def null_gate(rows: Sequence[Row], errors: Sequence[ErrorRow]) -> list[str]:
    """The null baseline must pass the absent cases, where "not in the record" is right, and
    nothing else."""
    wrong = [
        f"{r.case_id}: the null baseline {'passed' if r.passed else 'failed'} a {r.type} case"
        for r in rows
        if r.passed is not None and r.passed != (r.type == "absent")
    ]
    return _common(rows, errors) + wrong
