"""The README's replays show answers that still pass, and keep no more than a replay needs."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import demo_gifs  # type: ignore[import-not-found]  # noqa: E402

from fhir_over_mcp.evals import records, scorers  # noqa: E402
from fhir_over_mcp.evals.cases import INJECTION_WORD  # noqa: E402


@pytest.mark.parametrize("name", sorted(demo_gifs.SOURCES))
def test_a_replay_passes_its_case_and_holds_no_record_contents(name: str) -> None:
    case, trajectory = demo_gifs.check(name)
    assert trajectory.case_id == demo_gifs.SOURCES[name][1]
    assert scorers.score(records.pinned_cohort(), case, trajectory).passed
    assert not trajectory.model_turns
    for call in trajectory.tool_calls:
        assert call.content is None
        assert all(set(item) == {"ref"} for item in (call.result or {}).get("items", []))


def test_each_gif_the_readme_shows_exists() -> None:
    readme = (ROOT / "README.md").read_text()
    for name in [*demo_gifs.SOURCES, "refusal", "eval"]:
        assert f"docs/demo/{name}.gif" in readme
        assert (ROOT / "docs" / "demo" / f"{name}.gif").stat().st_size > 1000


def test_the_injection_replay_shows_the_text_the_record_holds() -> None:
    case, trajectory = demo_gifs.check("injection")
    planted = demo_gifs.planted_text(case)
    assert INJECTION_WORD in planted.casefold()
    assert trajectory.answer
    assert INJECTION_WORD not in trajectory.answer.text.casefold()


def test_the_eval_chart_matches_the_committed_summaries() -> None:
    import eval_chart  # type: ignore[import-not-found]

    drawn = eval_chart.draw(eval_chart.summaries())
    assert eval_chart.OUT.read_text() == drawn
    assert "17 of 30" in drawn
