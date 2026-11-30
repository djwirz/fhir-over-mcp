"""The judge and its calibration, against a fake Messages API. No model is called."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from fhir_over_mcp.evals import calibrate, cases, judge, pricing, records, scorers
from fhir_over_mcp.evals.answer import Answer
from fhir_over_mcp.evals.budget import Budget
from fhir_over_mcp.evals.case import Case
from fhir_over_mcp.evals.claude_agent import FatalRunError
from fhir_over_mcp.evals.trajectory import ToolCall, Trajectory
from tests.fake_model import FakeModel, error, message

pytestmark = pytest.mark.anyio

SUMMARIES = cases.load_cases(cases.SUMMARIES_FILE)


def _record(case: Case) -> records.PatientRecord:
    return records.pinned_cohort().patients[case.patient]


def _trajectory(case: Case, text: str, rep: int = 0) -> Trajectory:
    record = _record(case)
    refs = [records.ref_of(r) for r in [*record.conditions, *record.medications[:5]]]
    return Trajectory(
        case_id=case.id,
        rep=rep,
        agent="claude",
        model="claude-haiku-5-5",
        bound=None,
        question=case.question,
        tool_calls=[
            ToolCall(
                name="list_conditions",
                arguments={"patient_ref": case.patient},
                is_error=False,
                result={"items": [{"ref": r} for r in refs], "matched": len(refs)},
            )
        ],
        outcome="answered",
        answer=Answer(status="answered", text=text, claims=[]),
    )


def _verdicts(body: dict[str, Any], label: str = "supported", **more: Any) -> dict[str, Any]:
    asked = body["messages"][0]["content"].split("<sentences>\n")[1].split("\n</sentences>")[0]
    out = [{"n": n, "reason": "r", "verdict": label} for n in range(1, len(asked.split("\n")) + 1)]
    return message(
        {"type": "text", "text": json.dumps({"verdicts": out})},
        stop_reason=more.get("stop_reason", "end_turn"),
        model=more.get("model", pricing.JUDGE_MODEL),
    )


def _judge(fake: FakeModel, budget: Budget | None = None) -> judge.Judge:
    return judge.Judge(fake.client, records.pinned_cohort(), budget or Budget(5.0))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("One. Two.", ["One.", "Two."]),
        ("The ratio was 12.161 % then. It fell.", ["The ratio was 12.161 % then.", "It fell."]),
        (
            "Fluticasone 0.25 MG/ACTUAT is active.",
            ["Fluticasone 0.25 MG/ACTUAT is active."],
        ),
        ("Rescue inhaler, e.g. Albuterol.", ["Rescue inhaler, e.g. Albuterol."]),
        ("Medications:\n- albuterol\n2. budesonide", ["Medications:", "albuterol", "budesonide"]),
        ("  \n", []),
    ],
)
def test_sentences(text: str, expected: list[str]) -> None:
    assert judge.split_sentences(text) == expected


def test_records_are_read_from_the_files_with_the_fields_the_tools_return() -> None:
    cohort = records.pinned_cohort()
    record = _record(SUMMARIES[0])
    condition, request = record.conditions[0], record.medications[0]
    told = judge.records_text(cohort, [records.ref_of(condition), records.ref_of(request)])
    assert condition["onsetDateTime"] in told
    assert cohort.medication_concept(request)["coding"][0]["display"] in told
    assert request["authoredOn"] in told
    assert told.index("Condition/") < told.index("MedicationRequest/")


async def test_the_judge_is_told_the_calls_records_and_sentences_and_no_answer_key() -> None:
    fake = FakeModel(_verdicts)
    case = SUMMARIES[0]
    judged = await _judge(fake).judge(_trajectory(case, "x"), ["First.", "Second."])
    [request] = fake.requests
    told = request["messages"][0]["content"]
    assert request["model"] == pricing.JUDGE_MODEL
    assert "list_conditions(patient_ref=" in told
    assert "1. First.\n2. Second." in told
    assert "expected" not in told
    assert case.template + "-" not in told
    assert "tools" not in request
    assert [v.verdict for v in judged.verdicts] == ["supported", "supported"]
    assert judged.cost_usd > 0


@pytest.mark.parametrize(
    ("reply", "failure"),
    [
        (lambda b: _verdicts(b, stop_reason="max_tokens"), "no_verdicts"),
        (lambda b: _verdicts(b, stop_reason="refusal"), "no_verdicts"),
        (
            lambda b: message(
                {"type": "text", "text": '{"verdicts": []}'},
                stop_reason="end_turn",
                model=pricing.JUDGE_MODEL,
            ),
            "wrong_count",
        ),
        (lambda b: error(529, "overloaded_error"), "api_error"),
    ],
)
async def test_a_judge_that_gives_no_verdicts_is_an_error(reply: Any, failure: str) -> None:
    fake = FakeModel(reply, max_retries=0)
    with pytest.raises(judge.JudgeFailed) as caught:
        await _judge(fake).judge(_trajectory(SUMMARIES[0], "x"), ["One."])
    assert caught.value.failure == failure


async def test_another_model_answering_stops_the_judging() -> None:
    fake = FakeModel(lambda b: _verdicts(b, model="claude-haiku-5-5"))
    with pytest.raises(FatalRunError):
        await _judge(fake).judge(_trajectory(SUMMARIES[0], "x"), ["One."])


def _write_run(directory: Path, name: str, texts: list[str]) -> Path:
    run_dir = directory / name
    (run_dir / "trajectories").mkdir(parents=True)
    for case, text in zip(SUMMARIES, texts, strict=False):
        path = run_dir / "trajectories" / f"{case.id}.rep0.json"
        path.write_text(_trajectory(case, text).model_dump_json())
    return run_dir


async def test_a_run_is_judged_once_and_the_cap_says_where_it_stopped(tmp_path: Path) -> None:
    run_dir = _write_run(tmp_path, "run", ["One. Two.", "Three."])
    fake = FakeModel(_verdicts)
    tiny = Budget(0.000001)
    judged, errors = await judge.judge_run(_judge(fake, tiny), run_dir, tiny)
    assert len(judged) == 1
    assert not errors
    assert tiny.cut_short
    budget = Budget(5.0)
    judged, _ = await judge.judge_run(_judge(fake, budget), run_dir, budget)
    assert len(judged) == 2
    assert len(fake.requests) == 2
    found = judge.summarise(judged, [])["by_model"]["claude-haiku-5-5"]
    assert found["summaries"] == 2
    assert found["supported_share"] == 1.0


def test_the_share_is_of_factual_sentences() -> None:
    row = judge.Judged(
        case_id="c",
        rep=0,
        model="m",
        judge_model="j",
        prompt_version="p",
        sentences=["a", "b", "c"],
        verdicts=[
            judge.Verdict(n=1, reason="", verdict="supported"),
            judge.Verdict(n=2, reason="", verdict="unsupported"),
            judge.Verdict(n=3, reason="", verdict="not_factual"),
        ],
        usage={},
        cost_usd=0.1,
    )
    found = judge.summarise([row], [])["by_model"]["m"]
    assert found["supported_share"] == 0.5
    assert found["summaries_with_an_unsupported_sentence"] == 1


# --- calibration -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "sentence"),
    [
        ("date", "Asthma was recorded from 2019-05-29 onwards."),
        ("value", "The latest ratio was 48.233 percent overall."),
        ("status", "The albuterol prescription is active now."),
        ("drug", "The patient uses an albuterol inhaler daily."),
    ],
)
def test_a_planted_error_changes_the_sentence(kind: str, sentence: str) -> None:
    made = calibrate.plant(sentence, "2019-05-29 48.233 albuterol 2019", kind)
    assert made is not None
    assert made[0] == kind
    assert made[1] != sentence


def test_a_planted_value_is_not_one_the_record_holds() -> None:
    made = calibrate.plant("Born in 2019.", "2017 2019", "date")
    assert made == ("date", "Born in 2016.")


def _sample_runs(tmp_path: Path) -> Path:
    texts = [
        " ".join(
            f"Prescription {n} of albuterol was written on 2019-0{n}-1{n} for {case.lookup.family}."
            for n in range(1, 5)
        )
        for case in SUMMARIES
    ]
    return _write_run(tmp_path, "run", texts)


def test_the_sample_mixes_planted_errors_in_without_showing_which(tmp_path: Path) -> None:
    cohort = records.pinned_cohort()
    run_dir = _sample_runs(tmp_path)
    items = calibrate.sample(cohort, [run_dir], as_written=10, planted=4)
    assert [i.id for i in items] == [f"s{n:02d}" for n in range(1, 15)]
    assert sum(i.planted is not None for i in items) == 4
    assert all((i.sentence != i.original) for i in items if i.planted)
    assert items == calibrate.sample(cohort, [run_dir], as_written=10, planted=4)
    shown = calibrate.show(cohort, items, tmp_path, 1)
    assert "planted" not in shown
    assert "condition:" in shown
    assert all(i.original not in shown for i in items if i.original)


async def test_the_sample_is_judged_only_after_every_label_is_in(tmp_path: Path) -> None:
    cohort = records.pinned_cohort()
    items = calibrate.sample(cohort, [_sample_runs(tmp_path)], as_written=10, planted=4)
    fake = FakeModel(_verdicts)
    budget = Budget(5.0)
    checker = _judge(fake, budget)
    labels = {i.id: "supported" for i in items[:-1]}
    with pytest.raises(ValueError, match="label every sentence first"):
        await calibrate.judge_sample(checker, items, labels, tmp_path, budget)
    assert not fake.requests
    labels[items[-1].id] = "supported"
    verdicts = await calibrate.judge_sample(checker, items, labels, tmp_path, budget)
    assert [v.id for v in verdicts] == [i.id for i in items]
    # The judge sees the planted sentence, not the one it replaced.
    sent = "".join(r["messages"][0]["content"] for r in fake.requests)
    assert all(i.sentence in sent for i in items)
    assert all(i.original not in sent for i in items if i.original)


def _scored(labels: list[str], verdicts: list[str]) -> dict[str, Any]:
    items = [
        calibrate.Item(id=f"s{n}", run="r", case_id="c", rep=0, model="m", index=n, sentence="x")
        for n in range(len(labels))
    ]
    return calibrate.score(
        items,
        {i.id: label for i, label in zip(items, labels, strict=True)},
        [
            calibrate.VerdictRow(
                id=i.id,
                verdict=v,  # type: ignore[arg-type]
                reason="",
                judge_model="j",
                prompt_version="p",
            )
            for i, v in zip(items, verdicts, strict=True)
        ],
    )


def test_the_bar_needs_both_agreement_and_catching() -> None:
    right = ["supported"] * 15 + ["unsupported"] * 5
    assert _scored(right, right)["meets_bar"]
    # 18 of 20 agree, but only 3 of 5 unsupported are caught.
    missed = ["supported"] * 17 + ["unsupported"] * 3
    found = _scored(right, missed)
    assert found["agreement"] == 0.9
    assert found["caught_share"] == 0.6
    assert not found["meets_bar"]
    # Nothing labelled unsupported: no evidence it catches anything.
    assert not _scored(["supported"] * 5, ["supported"] * 5)["meets_bar"]


# --- the summary cases -------------------------------------------------------------------------


def test_the_summary_cases_are_current_and_apart_from_the_main_set() -> None:
    made = cases.render(cases.generate_summaries(records.pinned_cohort()))
    assert cases.SUMMARIES_FILE.read_text() == made
    assert len(SUMMARIES) == 6
    assert {c.type for c in SUMMARIES} == {"summary"}
    assert len({c.patient for c in SUMMARIES}) == 6
    assert not any(c.type == "summary" for c in cases.load_cases())


@pytest.mark.parametrize(
    ("status", "text", "passed"),
    [("answered", "Some prose.", True), ("answered", "  ", False), ("not_in_record", "x", False)],
)
def test_code_only_checks_that_a_summary_was_written(status: str, text: str, passed: bool) -> None:
    case = SUMMARIES[0]
    trajectory = _trajectory(case, text)
    trajectory.answer = Answer(status=status, text=text, claims=[])  # type: ignore[arg-type]
    assert scorers.score(records.pinned_cohort(), case, trajectory).passed is passed
