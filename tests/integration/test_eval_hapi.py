"""The eval end to end against HAPI: stable ids, oracle, null, and a dead server.

Ground truth never comes from here: these check the tools and the runner against the case set.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from fhir_over_mcp.config import FhirSettings
from fhir_over_mcp.evals import agent, cases, pricing, records, report, run
from fhir_over_mcp.evals.budget import Budget
from fhir_over_mcp.evals.case import Case
from fhir_over_mcp.evals.claude_agent import ClaudeAgent, FatalRunError
from fhir_over_mcp.evals.trajectory import Trajectory
from tests.fake_model import MODEL, USAGE, FakeModel, error, final, message, tool_use

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CASES = cases.load_cases()
BY_ID = {c.id: c for c in CASES}


def _settings(base: str) -> FhirSettings:
    return FhirSettings(base_url=base, allowlist=[base])


async def _run(
    chosen: agent.Agent, subset: list[Case], base: str, out: Path, budget: Budget | None = None
) -> tuple[list[run.Row], list[run.ErrorRow]]:
    return await run.run(
        chosen,
        subset,
        _settings(base),
        records.pinned_cohort(),
        out_dir=out,
        run_id="test",
        cases_version=cases.version(),
        budget=budget,
    )


def test_the_server_has_the_files_ids_and_content(fhir_base: str) -> None:
    cohort = records.pinned_cohort()
    for case in CASES[::5]:
        for claim in case.expected.claims:
            for ref in claim.refs[:2]:
                response = httpx.get(f"{fhir_base}/{ref}", timeout=30)
                response.raise_for_status()
                subject = response.json().get("subject", {}).get("reference", ref)
                assert subject == cohort.owner[ref], ref


async def test_oracle_passes_and_the_tools_return_exactly_what_the_key_cites(
    fhir_base: str, tmp_path: Path
) -> None:
    out = tmp_path / "oracle"
    rows, errors = await _run(agent.OracleAgent(CASES), CASES, fhir_base, out)
    assert report.oracle_gate(rows, errors) == []
    assert sum(r.guard_refused for r in rows) == sum(c.type == "out_of_scope" for c in CASES)
    assert run.read_run(out) == (rows, errors)

    cohort = records.pinned_cohort()
    for path in (out / "trajectories").glob("*.json"):
        trajectory = Trajectory.model_validate_json(path.read_text())
        case = BY_ID[trajectory.case_id]
        if case.bound is not None:
            continue
        last = trajectory.tool_calls[-1].result
        assert last is not None, case.id
        assert not last.get("truncated"), case.id
        got = {item["ref"] for item in last.get("items", [last])}
        cited = {ref for claim in case.expected.claims for ref in claim.refs}
        if case.query.kind == "observations":
            # Date and latest filters on the server must agree with the key's own reading.
            assert got == cited, case.id
        else:
            assert cited <= got, case.id
        assert all(cohort.owner[ref] == case.patient for ref in got), case.id


async def test_null_passes_only_the_absent_cases(fhir_base: str, tmp_path: Path) -> None:
    rows, errors = await _run(agent.NullAgent(), CASES, fhir_base, tmp_path / "null")
    assert report.null_gate(rows, errors) == []
    assert {r.case_id for r in rows if r.passed} == {c.id for c in CASES if c.type == "absent"}


async def test_the_scripted_agents_hold_on_the_summary_cases(
    fhir_base: str, tmp_path: Path
) -> None:
    summaries = cases.load_cases(cases.SUMMARIES_FILE)
    rows, errors = await _run(agent.OracleAgent(summaries), summaries, fhir_base, tmp_path / "o")
    assert report.oracle_gate(rows, errors) == []
    rows, errors = await _run(agent.NullAgent(), summaries, fhir_base, tmp_path / "n")
    assert report.null_gate(rows, errors) == []


async def test_a_dead_fhir_server_is_an_error_not_a_wrong_answer(tmp_path: Path) -> None:
    subset = [CASES[0], next(c for c in CASES if c.type == "out_of_scope")]
    dead = "http://localhost:1/fhir"
    rows, errors = await _run(agent.OracleAgent(CASES), subset, dead, tmp_path / "dead")
    # Both attempts start with a search, which can't be run.
    assert rows == []
    assert {e.failure for e in errors} == {"fhir_unavailable"}


async def test_preflight_names_a_cohort_that_is_not_loaded(fhir_base: str) -> None:
    missing = [CASES[0].model_copy(update={"patient": "Patient/not-loaded"}), *CASES[1:]]
    with pytest.raises(run.NotLoaded, match="cohort load"):
        await run.preflight(_settings(fhir_base), missing)
    await run.preflight(_settings(fhir_base), CASES)


def _careless_model(body: dict[str, Any]) -> dict[str, Any]:
    """Searches once for the name in the question, then says it isn't recorded."""
    if len(body["messages"]) == 1:
        assert {t["name"] for t in body["tools"]} >= {"search_patients", "list_medications"}
        return message(
            tool_use("search_patients", {"name": body["messages"][0]["content"].split()[-3]}),
            stop_reason="tool_use",
        )
    return final()


async def test_the_claude_agent_runs_against_the_real_server_and_is_costed(
    fhir_base: str, tmp_path: Path
) -> None:
    fake = FakeModel(_careless_model)
    budget = Budget(1.0)
    subset = [CASES[0], next(c for c in CASES if c.type == "out_of_scope")]
    rows, errors = await _run(
        ClaudeAgent(fake.client, MODEL, budget), subset, fhir_base, tmp_path / "claude", budget
    )
    assert errors == []
    assert [r.breaches for r in rows] == [[], []]
    assert all(r.model == MODEL and r.effort == "medium" and r.prompt_version for r in rows)
    assert sum(r.cost_usd or 0 for r in rows) == pytest.approx(budget.spent_usd)
    summary = report.summarise(rows, errors)
    assert summary["tokens"]["input_tokens"] == 4 * 1000
    assert "cost: $" in report.table(summary)


async def test_the_cost_cap_cuts_a_run_short_and_says_where(fhir_base: str, tmp_path: Path) -> None:
    fake = FakeModel(_careless_model)
    one_attempt = 2 * pricing.cost(MODEL, USAGE)
    budget = Budget(one_attempt * 1.5)
    rows, errors = await _run(
        ClaudeAgent(fake.client, MODEL, budget), CASES[:3], fhir_base, tmp_path / "cap", budget
    )
    assert (len(rows), errors) == (1, [])
    assert budget.cut_short == f"before {CASES[1].id}, repetition 1 of 1"
    assert "CUT SHORT" in report.table(report.summarise(rows, errors, cut_short=budget.cut_short))


async def test_api_failures_go_to_errors_and_fatal_ones_stop_the_run(
    fhir_base: str, tmp_path: Path
) -> None:
    down = FakeModel(lambda _: error(529, "overloaded_error"), max_retries=0)
    rows, errors = await _run(
        ClaudeAgent(down.client, MODEL, Budget(1)), CASES[:1], fhir_base, tmp_path / "down"
    )
    assert (rows, [e.failure for e in errors]) == ([], ["api_error"])

    locked = FakeModel(lambda _: error(401, "authentication_error"))
    with pytest.raises(FatalRunError):
        await _run(
            ClaudeAgent(locked.client, MODEL, Budget(1)), CASES[:2], fhir_base, tmp_path / "401"
        )
    assert len(locked.requests) == 1


# --- the late-sync set (ADR 0017) -----------------------------------------------------------


async def _run_late(
    chosen: agent.Agent, base: str, out: Path
) -> tuple[list[run.Row], list[run.ErrorRow]]:
    late = cases.load_cases(cases.LATE_SYNC_FILE)
    return await run.run(
        chosen,
        late,
        _settings(base),
        cases.cohort_for("late-sync"),
        out_dir=out,
        run_id="test",
        cases_version=cases.version(cases.LATE_SYNC_FILE),
    )


async def test_the_scripted_agents_hold_on_the_late_sync_cases(
    fhir_base: str, tmp_path: Path
) -> None:
    from fhir_over_mcp.cohort.load import load_late_sync
    from fhir_over_mcp.evals import late_sync

    load_late_sync(fhir_base, late_sync.FIXTURE)
    await run.preflight_for("late-sync", _settings(fhir_base))
    rows, errors = await _run_late(agent.OracleAgent(cases.load_cases(cases.LATE_SYNC_FILE)),
                                   fhir_base, tmp_path / "o")  # fmt: skip
    assert report.oracle_gate(rows, errors) == []
    rows, errors = await _run_late(agent.NullAgent(), fhir_base, tmp_path / "n")
    assert report.null_gate(rows, errors) == []
    assert {r.case_id for r in rows if r.passed} == {
        c.id for c in cases.load_cases(cases.LATE_SYNC_FILE) if c.type == "absent"
    }
