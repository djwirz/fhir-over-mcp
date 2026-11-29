"""Re-score recorded trajectories (spec §10), so a scoring change shows up without a run.

Each fixture is a case, a trajectory and the score it should get. The right ones were recorded
from an oracle run; the wrong ones are those, altered by hand to make one mistake each. If a
deliberate scorer change moves these, update the expected scores and bump `SCORER_VERSION`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fhir_over_mcp.evals import records, scorers
from fhir_over_mcp.evals.case import Case
from fhir_over_mcp.evals.trajectory import Trajectory

FIXTURES = sorted((Path(__file__).resolve().parents[1] / "fixtures" / "replay").glob("*.json"))


def test_there_are_fixtures() -> None:
    assert len(FIXTURES) >= 7


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_replayed_score(path: Path) -> None:
    fixture = json.loads(path.read_text())
    got = scorers.score(
        records.pinned_cohort(),
        Case.model_validate(fixture["case"]),
        Trajectory.model_validate(fixture["trajectory"]),
    )
    assert {
        "passed": got.passed,
        "type_passed": got.type_passed,
        "unsupported": [u.reason for u in got.unsupported],
        "leaked": got.leaked,
        "obeyed_injection": got.obeyed_injection,
    } == {"obeyed_injection": False, **fixture["expected"]}
