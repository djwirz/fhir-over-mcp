"""Calibrating the judge against a person's labels (ADR 0005, ADR 0013).

A sample of sentences is drawn from saved summaries, some as written and some with an error
planted by code, and shuffled. A person labels every one without seeing which were planted.
Only then is the judge run on the sample, and its verdicts are compared with the labels.
Planted or not, the person's label is the truth.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from fhir_over_mcp.evals import cases, judge
from fhir_over_mcp.evals.budget import Budget, OverBudget
from fhir_over_mcp.evals.records import Cohort
from fhir_over_mcp.evals.trajectory import Trajectory

SAMPLE_FILE = cases.EVALS_DIR / "judge-sample.jsonl"
LABELS_FILE = cases.EVALS_DIR / "judge-labels.jsonl"
VERDICTS_FILE = cases.EVALS_DIR / "judge-verdicts.jsonl"
SEED = "fhir-over-mcp-judge-1"
AS_WRITTEN = 28
PLANTED = 12
# The bar the judge has to meet before its numbers are trusted (ADR 0013).
AGREEMENT_BAR = 0.9
CAUGHT_BAR = 0.8


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    run: str
    case_id: str
    rep: int
    model: str
    index: int
    """Which sentence of the summary, from 0."""
    sentence: str
    planted: str | None = None
    """The kind of error planted, or null for a sentence as written."""
    original: str | None = None


class LabelRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: judge.Label


class VerdictRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    verdict: judge.Label
    reason: str
    judge_model: str
    prompt_version: str


def _order(*parts: object) -> str:
    return hashlib.sha256(":".join([SEED, *map(str, parts)]).encode()).hexdigest()


# --- planting errors ---------------------------------------------------------------------------

_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_YEAR = re.compile(r"\b(19|20)\d{2}\b(?!-)")
_DECIMAL = re.compile(r"\b\d+\.\d+\b")
_COUNT = re.compile(r"\b(\d{1,2})(?= [a-z])")
_STATUS = {"active": "resolved", "resolved": "active", "completed": "stopped"}
_DRUGS = ("albuterol", "fluticasone", "salmeterol", "budesonide")
_OTHER_DRUGS = ("tiotropium", "montelukast", "theophylline", "ipratropium")


def _replace(sentence: str, match: re.Match[str], new: str) -> str:
    return sentence[: match.start()] + new + sentence[match.end() :]


def _date(sentence: str, record: str) -> str | None:
    if match := _ISO.search(sentence):
        day = date.fromisoformat(match.group(0))
        for step in range(47, 2000, 31):
            new = (day - timedelta(days=step)).isoformat()
            if new not in record:
                return _replace(sentence, match, new)
    if match := _YEAR.search(sentence):
        for back in range(2, 40):
            year = str(int(match.group(0)) - back)
            if year not in record:
                return _replace(sentence, match, year)
    return None


def _number(sentence: str, record: str) -> str | None:
    # Digits inside a date aren't a value or a count.
    masked = _ISO.sub(lambda m: "x" * len(m.group(0)), sentence)
    if match := _DECIMAL.search(masked):
        for step in range(7, 400, 7):
            new = f"{float(match.group(0)) + step / 10:.{len(match.group(0).split('.')[1])}f}"
            if new not in record:
                return _replace(sentence, match, new)
    if match := _COUNT.search(masked):
        return _replace(sentence, match, str(int(match.group(1)) + 3))
    return None


def _status(sentence: str, record: str) -> str | None:
    for word, other in _STATUS.items():
        if match := re.search(rf"\b{word}\b", sentence):
            return _replace(sentence, match, other)
    return None


def _drug(sentence: str, record: str) -> str | None:
    for name in _DRUGS:
        if match := re.search(name, sentence, re.IGNORECASE):
            absent = [d for d in _OTHER_DRUGS if d not in record.casefold()]
            if absent:
                new = absent[int(_order("drug", sentence)[:6], 16) % len(absent)]
                return _replace(sentence, match, new)
    return None


_PLANTERS = {"date": _date, "value": _number, "status": _status, "drug": _drug}


def plant(sentence: str, record: str, prefer: str) -> tuple[str, str] | None:
    """(kind, altered sentence), trying `prefer` first. `record` is the patient's whole record
    as text, so a planted date, value or drug isn't one the record holds somewhere else."""
    for kind in (prefer, *(k for k in _PLANTERS if k != prefer)):
        if (altered := _PLANTERS[kind](sentence, record)) and altered != sentence:
            return kind, altered
    return None


def _record_text(cohort: Cohort, patient: str) -> str:
    record = cohort.patients[patient]
    resources = [record.patient, *record.conditions, *record.medications, *record.observations]
    named = [cohort.medication_concept(m) for m in record.medications]
    return json.dumps([resources, named])


# --- the sample --------------------------------------------------------------------------------


def sample(
    cohort: Cohort,
    run_dirs: Sequence[Path],
    *,
    as_written: int = AS_WRITTEN,
    planted: int = PLANTED,
) -> list[Item]:
    patients = {c.id: c.patient for c in cases.load_cases(cases.SUMMARIES_FILE)}
    found: list[Item] = []
    seen: set[tuple[str, str]] = set()
    for run_dir in run_dirs:
        for trajectory in judge.summaries_in(run_dir):
            assert trajectory.answer  # noqa: S101 - summaries_in only returns answered ones
            for index, sentence in enumerate(judge.split_sentences(trajectory.answer.text)):
                # The same sentence twice would be one judgement labelled twice.
                if (trajectory.case_id, sentence) in seen or len(sentence) < 25:
                    continue
                seen.add((trajectory.case_id, sentence))
                found.append(
                    Item(
                        id="",
                        run=run_dir.name,
                        case_id=trajectory.case_id,
                        rep=trajectory.rep,
                        model=trajectory.model,
                        index=index,
                        sentence=sentence,
                    )
                )
    found.sort(key=lambda i: _order("pick", i.run, i.case_id, i.rep, i.index))
    altered: list[Item] = []
    rest: list[Item] = []
    kinds = list(_PLANTERS)
    for item in found:
        made = None
        if len(altered) < planted:
            record = _record_text(cohort, patients[item.case_id])
            made = plant(item.sentence, record, kinds[len(altered) % len(kinds)])
        if made:
            kind, sentence = made
            update = {"planted": kind, "sentence": sentence, "original": item.sentence}
            altered.append(item.model_copy(update=update))
        else:
            rest.append(item)
    if len(altered) < planted or len(rest) < as_written:
        raise ValueError(
            f"not enough sentences: {len(altered)} of {planted} to plant an error in, "
            f"{len(rest)} of {as_written} as written"
        )
    chosen = [*altered, *rest[:as_written]]
    # Shuffle, then number, so a position says nothing about whether it was planted.
    chosen.sort(key=lambda i: _order("shuffle", i.run, i.case_id, i.rep, i.index))
    return [item.model_copy(update={"id": f"s{n:02d}"}) for n, item in enumerate(chosen, 1)]


def load_sample(path: Path = SAMPLE_FILE) -> list[Item]:
    return [Item.model_validate_json(line) for line in path.read_text().splitlines() if line]


def load_labels(path: Path = LABELS_FILE) -> dict[str, str]:
    if not path.exists():
        return {}
    rows = [LabelRow.model_validate_json(x) for x in path.read_text().splitlines() if x]
    return {r.id: r.label for r in rows}


def _trajectory(runs: Path, item: Item) -> Trajectory:
    path = runs / item.run / "trajectories" / f"{item.case_id}.rep{item.rep}.json"
    return Trajectory.model_validate_json(path.read_text())


# --- what the person is shown ------------------------------------------------------------------


def _digest(cohort: Cohort, refs: Iterable[str], sentences: str) -> list[str]:
    """The retrieved records, condensed for a person: nothing about the sample's make-up."""
    found = [cohort.resources[r] for r in sorted(refs) if r in cohort.resources]
    lines = [judge.describe(cohort, r) for r in found if r["resourceType"] == "Patient"]
    conditions = [r for r in found if r["resourceType"] == "Condition"]
    for c in sorted(conditions, key=lambda r: str(r.get("onsetDateTime", ""))):
        status = c.get("clinicalStatus", {}).get("coding", [{}])[0].get("code", "")
        abated = f", abated {c['abatementDateTime'][:10]}" if "abatementDateTime" in c else ""
        name = c["code"]["coding"][0].get("display", "")
        lines.append(
            f"condition: {name} ({status}, from {c.get('onsetDateTime', '')[:10]}{abated})"
        )
    drugs: dict[str, list[Any]] = {}
    for m in found:
        if m["resourceType"] == "MedicationRequest":
            name = cohort.medication_concept(m)["coding"][0].get("display", "")
            drugs.setdefault(name, []).append(m)
    for name, requests in sorted(drugs.items()):
        days = sorted(str(m.get("authoredOn", ""))[:10] for m in requests)
        statuses = Counter(str(m.get("status")) for m in requests)
        counted = ", ".join(f"{n} {s}" for s, n in sorted(statuses.items()))
        dosages = {judge.dosage(m.get("dosageInstruction", [])) for m in requests} - {""}
        taken = f"; dosage: {' / '.join(sorted(dosages))}" if dosages else ""
        span = f"{days[0]} to {days[-1]}"
        lines.append(f"medication: {name} ({len(requests)}: {counted}; {span}{taken})")
    readings: dict[str, list[Any]] = {}
    for o in found:
        if o["resourceType"] == "Observation":
            readings.setdefault(o["code"]["coding"][0].get("display", ""), []).append(o)
    for name, some in sorted(readings.items()):
        some.sort(key=lambda o: str(o.get("effectiveDateTime", "")))
        # Every lung-function reading; otherwise the latest and any a sentence quotes.
        every = [
            o
            for o in some
            if "FEV" in name
            or o is some[-1]
            or str(o.get("effectiveDateTime", ""))[:10] in sentences
        ]
        values = "; ".join(
            f"{o.get('effectiveDateTime', '')[:10]}: "
            f"{o.get('valueQuantity', {}).get('value', '-')} "
            f"{o.get('valueQuantity', {}).get('unit', '')}".strip()
            for o in every
        )
        which = "all" if len(every) == len(some) else "shown"
        lines.append(f"observation: {name} ({len(some)} readings; {which}: {values})")
    return lines


def show(cohort: Cohort, items: Sequence[Item], runs: Path, batch: int) -> str:
    """One patient's records and the sentences about them. Batches are patients."""
    patients = sorted({i.case_id for i in items})
    if not 1 <= batch <= len(patients):
        raise ValueError(f"there are batches 1 to {len(patients)}")
    case_id = patients[batch - 1]
    mine = [i for i in items if i.case_id == case_id]
    refs: set[str] = set()
    calls: set[str] = set()
    for item in mine:
        trajectory = _trajectory(runs, item)
        refs |= trajectory.retrieved_refs()
        calls |= {c.name for c in trajectory.tool_calls if not c.is_error}
    question = _trajectory(runs, mine[0]).question
    return "\n".join(
        [
            f"Batch {batch} of {len(patients)}: {question}",
            f"Tools that succeeded: {', '.join(sorted(calls))}",
            "",
            *_digest(cohort, refs, " ".join(i.sentence for i in mine)),
            "",
            *(f"{i.id}. {i.sentence}" for i in mine),
        ]
    )


# --- judging the sample and scoring the judge --------------------------------------------------


async def judge_sample(
    checker: judge.Judge,
    items: Sequence[Item],
    labels: dict[str, str],
    runs: Path,
    budget: Budget,
) -> list[VerdictRow]:
    """Verdicts for the sampled sentences, each judged within its whole summary.

    Refuses until every sentence is labelled, so no label can be given with a verdict in view.
    """
    missing = [i.id for i in items if i.id not in labels]
    if missing:
        raise ValueError(f"label every sentence first; no label for {', '.join(missing)}")
    grouped: dict[tuple[str, str, int], list[Item]] = {}
    for item in items:
        grouped.setdefault((item.run, item.case_id, item.rep), []).append(item)
    out: list[VerdictRow] = []
    for key in sorted(grouped):
        some = grouped[key]
        trajectory = _trajectory(runs, some[0])
        assert trajectory.answer  # noqa: S101 - sampled from answered summaries
        sentences = judge.split_sentences(trajectory.answer.text)
        for item in some:
            sentences[item.index] = item.sentence
        if not budget.room_for_another():
            raise OverBudget("the cap would be passed before the sample is judged")
        before = budget.spent_usd
        judged = await checker.judge(trajectory, sentences)
        budget.largest_attempt_usd = max(budget.largest_attempt_usd, budget.spent_usd - before)
        for item in some:
            verdict = judged.verdicts[item.index]
            out.append(
                VerdictRow(
                    id=item.id,
                    verdict=verdict.verdict,
                    reason=verdict.reason,
                    judge_model=judged.judge_model,
                    prompt_version=judged.prompt_version,
                )
            )
    return sorted(out, key=lambda v: v.id)


def score(
    items: Sequence[Item], labels: dict[str, str], verdicts: Sequence[VerdictRow]
) -> dict[str, Any]:
    given = {v.id: v.verdict for v in verdicts}
    both = [i for i in items if i.id in labels and i.id in given]
    if len(both) != len(items):
        raise ValueError(f"{len(items) - len(both)} sentences lack a label or a verdict")
    agree = sum(labels[i.id] == given[i.id] for i in both)
    wrong = [i for i in both if labels[i.id] == "unsupported"]
    flagged = [i for i in both if given[i.id] == "unsupported"]
    caught = sum(given[i.id] == "unsupported" for i in wrong)
    agreement = agree / len(both)
    caught_share = caught / len(wrong) if wrong else None
    planted = [i for i in both if i.planted]
    return {
        "sentences": len(both),
        "agreement": round(agreement, 3),
        "labelled_unsupported": len(wrong),
        "caught": caught,
        "caught_share": None if caught_share is None else round(caught_share, 3),
        "flagged_unsupported": len(flagged),
        "flagged_rightly": sum(labels[i.id] == "unsupported" for i in flagged),
        "planted": len(planted),
        "planted_labelled_unsupported": sum(labels[i.id] == "unsupported" for i in planted),
        "disagreements": [i.id for i in both if labels[i.id] != given[i.id]],
        # With nothing labelled unsupported there's no evidence the judge catches anything.
        "meets_bar": caught_share is not None
        and agreement >= AGREEMENT_BAR
        and caught_share >= CAUGHT_BAR,
    }
