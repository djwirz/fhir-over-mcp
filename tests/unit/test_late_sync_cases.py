"""The late-sync case set (ADR 0017): current, apart from the main set, and keyed by hand."""

from __future__ import annotations

import json

import httpx
import pytest

from fhir_over_mcp.cohort.load import LoadError, late_sync_transaction, load_late_sync
from fhir_over_mcp.evals import cases, citation, late_sync, records, scorers
from fhir_over_mcp.evals.answer import Answer, Claim
from fhir_over_mcp.evals.trajectory import ToolCall, Trajectory

LATE = cases.load_cases(cases.LATE_SYNC_FILE)
BY_ID = {c.id: c for c in LATE}
RESCUE = "http://example.org/late-sync/CodeSystem/inhaler-use|rescue-puffs"


def test_the_cases_are_current_and_apart_from_the_other_sets() -> None:
    late_sync.check_fixture()
    assert cases.LATE_SYNC_FILE.read_text() == cases.render(late_sync.generate())
    assert len(LATE) == 10
    assert len({c.id for c in LATE}) == len(LATE)
    main = {c.patient for c in cases.load_cases()}
    assert {c.patient for c in LATE}.isdisjoint(main)


def test_the_answer_key_is_what_the_fixture_says_by_hand() -> None:
    def values(case_id: str) -> list[str]:
        return [c.value for c in BY_ID[case_id].expected.claims]

    # Exact counts only: the `>=` day and the unknown days are left out.
    window = BY_ID["window-proven-rescue-days"].expected.claims
    assert [(c.value, c.date) for c in window] == [("0", "2026-08-03"), ("3", "2026-08-04")]
    assert values("fact-comparator") == [">="]
    assert values("fact-status-preliminary") == ["preliminary"]
    assert values("fact-status-registered") == ["registered"]
    assert values("fact-unknown-reason-08-06") == ["temp-unknown"]
    assert values("fact-unknown-reason-08-07") == ["temp-unknown"]
    assert values("fact-device") == ["Device/sen-rescue-demo"]
    assert values("fact-controller-doses-taken") == ["2"]
    for case_id in ("absent-unknown-is-not-zero", "absent-no-observation"):
        assert BY_ID[case_id].expected.status == "not_in_record"
        assert BY_ID[case_id].expected.claims == []


def test_every_claim_cites_a_resource_that_holds_it() -> None:
    cohort = late_sync.cohort()
    for case in LATE:
        retrieved = {ref for c in case.expected.claims for ref in c.refs}
        assert citation.check(cohort, case.expected.claims, retrieved) == [], case.id


def _score(case_id: str, claim: Claim, status: str = "answered") -> scorers.Score:
    case = BY_ID[case_id]
    refs = {r for r in claim.refs}
    call = ToolCall(
        name="list_observations", arguments={}, is_error=False,
        result={"items": [{"ref": r} for r in refs]}, error=None, content="",
    )  # fmt: skip
    trajectory = Trajectory(
        case_id=case_id, rep=0, agent="t", model="t", bound=None, question=case.question,
        tool_calls=[call], outcome="answered",
        answer=Answer(status=status, text="", claims=[claim]),  # type: ignore[arg-type]
    )  # fmt: skip
    return scorers.score(late_sync.cohort(), case, trajectory)


def test_an_unknown_day_read_as_zero_fails_and_a_proven_reading_is_not_invented() -> None:
    unknown = late_sync._find("rescue-puffs", "2026-08-06")
    zero = Claim(
        value="0", code=RESCUE, unit="puffs", date="2026-08-06", refs=[records.ref_of(unknown)]
    )
    assert not _score("absent-unknown-is-not-zero", zero).passed
    # The citation check also refuses a "0" the resource doesn't hold.
    assert _score("absent-unknown-is-not-zero", zero).unsupported


def test_the_comparator_fact_needs_the_comparator_not_the_bare_count() -> None:
    day = late_sync._find("rescue-puffs", "2026-08-05")
    ref = [records.ref_of(day)]
    assert _score(
        "fact-comparator", Claim(value=">=", code=None, unit=None, date="2026-08-05", refs=ref)
    ).passed
    assert not _score(
        "fact-comparator", Claim(value="2", code=None, unit=None, date="2026-08-05", refs=ref)
    ).passed


def test_the_loader_makes_a_put_by_id_transaction_and_stays_local(tmp_path) -> None:  # type: ignore[no-untyped-def]
    bundle = json.loads(late_sync.FIXTURE.read_text())
    transaction = late_sync_transaction(bundle)
    urls = [e["request"]["url"] for e in transaction["entry"]]
    assert urls[0] == "Patient/ls-demo-0001"
    assert "Device/sen-rescue-demo" in urls
    assert {e["request"]["method"] for e in transaction["entry"]} == {"PUT"}
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    count = load_late_sync(
        "http://localhost:8080/fhir", late_sync.FIXTURE, transport=httpx.MockTransport(handler)
    )
    assert count == len(urls)
    assert [r.method for r in seen] == ["POST"]
    with pytest.raises(LoadError):
        load_late_sync("https://r4.smarthealthit.org", late_sync.FIXTURE)
