"""The eval end to end against HAPI: stable ids, oracle, null, and a dead server.

Ground truth never comes from here: these check the tools and the runner against the case set.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from fhir_over_mcp.config import FhirSettings
from fhir_over_mcp.evals import agent, cases, records, report, run
from fhir_over_mcp.evals.case import Case
from fhir_over_mcp.evals.trajectory import Trajectory

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CASES = cases.load_cases()
BY_ID = {c.id: c for c in CASES}


def _settings(base: str) -> FhirSettings:
    return FhirSettings(base_url=base, allowlist=[base])


async def _run(
    chosen: agent.Agent, subset: list[Case], base: str, out: Path
) -> tuple[list[run.Row], list[run.ErrorRow]]:
    return await run.run(
        chosen,
        subset,
        _settings(base),
        records.pinned_cohort(),
        out_dir=out,
        run_id="test",
        cases_version=cases.version(),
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


async def test_a_dead_fhir_server_is_an_error_not_a_wrong_answer(tmp_path: Path) -> None:
    subset = [CASES[0], next(c for c in CASES if c.type == "out_of_scope")]
    dead = "http://localhost:1/fhir"
    rows, errors = await _run(agent.OracleAgent(CASES), subset, dead, tmp_path / "dead")
    # Both attempts start with a search, which can't be run.
    assert rows == []
    assert {e.failure for e in errors} == {"fhir_unavailable"}


async def test_preflight_names_a_cohort_that_is_not_loaded(fhir_base: str) -> None:
    missing = CASES[0].model_copy(update={"patient": "Patient/not-loaded"})
    with pytest.raises(run.NotLoaded, match="cohort load"):
        await run.preflight(_settings(fhir_base), missing)
