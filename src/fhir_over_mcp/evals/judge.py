"""The judge for free-text answers (spec §5, ADR 0013): is each sentence backed by the record?

Code splits the answer's text into sentences. A model other than the ones being judged is given
those sentences, the tool calls the agent made, and the resources it retrieved, read from the
bundle files rather than from the tool results. It returns one verdict per sentence.

It judges faithfulness only: what a summary leaves out isn't measured.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any, Literal

import anthropic
from pydantic import BaseModel, ConfigDict, ValidationError

from fhir_over_mcp.evals import pricing
from fhir_over_mcp.evals.budget import Budget, OverBudget
from fhir_over_mcp.evals.claude_agent import FATAL_ERRORS, FatalRunError
from fhir_over_mcp.evals.records import Cohort, Resource
from fhir_over_mcp.evals.trajectory import ToolCall, Trajectory

PROMPT_FILE = Path(__file__).with_name("judge_prompt.md")
MAX_TOKENS = 16_000
EFFORT = "medium"

Label = Literal["supported", "unsupported", "not_factual"]


class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    n: int
    reason: str
    verdict: Label


class Verdicts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdicts: list[Verdict]


class Judged(BaseModel):
    """One summary, judged. A line of `judge.jsonl`."""

    case_id: str
    rep: int
    model: str
    """The model that wrote the summary."""
    judge_model: str
    prompt_version: str
    sentences: list[str]
    verdicts: list[Verdict]
    usage: dict[str, int]
    cost_usd: float


class JudgeError(BaseModel):
    """A summary with no verdicts. A line of `judge_errors.jsonl`, never scored."""

    case_id: str
    rep: int
    model: str
    failure: str
    detail: str
    cost_usd: float | None = None


class JudgeFailed(Exception):
    def __init__(self, failure: str, detail: str, cost_usd: float | None = None) -> None:
        super().__init__(f"{failure}: {detail}")
        self.failure = failure
        self.detail = detail
        self.cost_usd = cost_usd


# --- sentences ---------------------------------------------------------------------------------

_BREAK = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[*]*[A-Z0-9])")
_MARKER = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_ABBREVIATIONS = ("e.g.", "i.e.", "vs.", "approx.", "Dr.", "Mr.", "Mrs.", "Ms.", "St.")


def split_sentences(text: str) -> list[str]:
    """Sentences and list lines. A decimal or a dose such as "0.25 MG" doesn't end one."""
    out: list[str] = []
    for line in text.splitlines():
        line = _MARKER.sub("", line).strip()
        if not line:
            continue
        held = ""
        for part in _BREAK.split(line):
            held = f"{held} {part}".strip()
            if not held.endswith(_ABBREVIATIONS):
                out.append(held)
                held = ""
        if held:
            out.append(held)
    return out


# --- what the judge is shown -------------------------------------------------------------------


def _concept(concept: Resource | None) -> str:
    concept = concept or {}
    codings = [
        f"{c.get('display', '')} ({c.get('system', '')}|{c.get('code', '')})"
        for c in concept.get("coding", [])
    ]
    return "; ".join(codings) or concept.get("text", "")


def _quantity(quantity: Resource | None) -> str:
    if not quantity:
        return ""
    return f"{quantity.get('value')} {quantity.get('unit', '')}".strip()


def dosage(instructions: Sequence[Resource]) -> str:
    out = []
    for item in instructions:
        if "text" in item:
            out.append(item["text"])
            continue
        parts = {k: item[k] for k in ("timing", "doseAndRate", "asNeededBoolean") if k in item}
        if parts:
            out.append(json.dumps(parts, separators=(",", ":")))
    return "; ".join(out)


def describe(cohort: Cohort, resource: Resource) -> str:
    """One resource as one line: the fields the tools return, as recorded."""
    kind = resource["resourceType"]
    ref = f"{kind}/{resource['id']}"
    fields: list[tuple[str, str]]
    if kind == "Patient":
        name = resource.get("name", [{}])[0]
        fields = [
            ("name", " ".join([*name.get("given", []), name.get("family", "")]).strip()),
            ("born", resource.get("birthDate", "")),
            ("sex", resource.get("gender", "")),
        ]
    elif kind == "Condition":
        status = resource.get("clinicalStatus", {}).get("coding", [{}])[0].get("code", "")
        fields = [
            ("condition", _concept(resource.get("code"))),
            ("clinical status", status),
            ("onset", resource.get("onsetDateTime", "")),
            ("abated", resource.get("abatementDateTime", "")),
        ]
    elif kind == "MedicationRequest":
        fields = [
            ("medication", _concept(cohort.medication_concept(resource))),
            ("status", resource.get("status", "")),
            ("authored", resource.get("authoredOn", "")),
            ("dosage", dosage(resource.get("dosageInstruction", []))),
        ]
    elif kind == "Observation":
        parts = [
            f"{_concept(c.get('code'))} = {_quantity(c.get('valueQuantity'))}"
            for c in resource.get("component", [])
        ]
        value = _quantity(resource.get("valueQuantity")) or _concept(
            resource.get("valueCodeableConcept")
        )
        fields = [
            ("date", resource.get("effectiveDateTime", "")),
            ("observation", _concept(resource.get("code"))),
            ("value", value or str(resource.get("valueString", ""))),
            ("components", "; ".join(parts)),
        ]
    else:
        fields = [("code", _concept(resource.get("code")))]
    return " | ".join([ref, *(f"{name}: {value}" for name, value in fields if value)])


def _when(resource: Resource) -> str:
    keys = ("onsetDateTime", "authoredOn", "effectiveDateTime")
    return str(next((resource[k] for k in keys if k in resource), ""))


def records_text(cohort: Cohort, refs: Iterable[str]) -> str:
    """The retrieved resources, by type and then date. A Medication is part of its request."""
    found = [
        cohort.resources[ref]
        for ref in refs
        if ref in cohort.resources and not ref.startswith("Medication/")
    ]
    order = ("Patient", "Condition", "MedicationRequest", "Observation")
    found.sort(key=lambda r: (order.index(r["resourceType"]), _when(r), r["id"]))
    return "\n".join(describe(cohort, r) for r in found)


def _call_line(call: ToolCall) -> str:
    arguments = ", ".join(f"{k}={v}" for k, v in call.arguments.items())
    if call.is_error or call.result is None:
        outcome = f"error, nothing retrieved: {call.error}"
    else:
        outcome = f"{call.result.get('matched', 0)} returned"
        if call.result.get("truncated"):
            outcome += ", truncated: more matched than were returned"
    return f"{call.name}({arguments}): {outcome}"


def request_text(cohort: Cohort, trajectory: Trajectory, sentences: Sequence[str]) -> str:
    """Everything the judge is told: no case, no expected answer, no labels."""
    calls = "\n".join(_call_line(c) for c in trajectory.tool_calls)
    numbered = "\n".join(f"{n}. {s}" for n, s in enumerate(sentences, start=1))
    return (
        f"<question>\n{trajectory.question}\n</question>\n"
        f"<tool_calls>\n{calls}\n</tool_calls>\n"
        f"<records>\n{records_text(cohort, trajectory.retrieved_refs())}\n</records>\n"
        f"<sentences>\n{numbered}\n</sentences>"
    )


# --- the call ----------------------------------------------------------------------------------


class Judge:
    def __init__(
        self,
        client: anthropic.AsyncAnthropic,
        cohort: Cohort,
        budget: Budget,
        *,
        model: str = pricing.JUDGE_MODEL,
        effort: str = EFFORT,
    ) -> None:
        if model not in pricing.PRICES:
            raise ValueError(f"no price for {model}, so the cost cap couldn't work")
        self.model = model
        self.effort = effort
        self._client = client
        self._cohort = cohort
        self._budget = budget
        self._system = PROMPT_FILE.read_text()

    @property
    def prompt_version(self) -> str:
        told = json.dumps([self._system, Verdicts.model_json_schema()], sort_keys=True)
        return hashlib.sha256(told.encode()).hexdigest()[:12]

    async def judge(self, trajectory: Trajectory, sentences: Sequence[str]) -> Judged:
        self._budget.check()
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": self._system,
            "messages": [
                {"role": "user", "content": request_text(self._cohort, trajectory, sentences)}
            ],
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": Verdicts.model_json_schema()},
            },
        }
        try:
            response = await self._client.messages.create(**request)
        except FATAL_ERRORS as e:
            raise FatalRunError(f"{type(e).__name__}: {e.message}") from e
        except anthropic.APIError as e:
            raise JudgeFailed("api_error", f"{type(e).__name__}: {e}") from e
        usage = pricing.usage_of(response.usage)
        # Count the money before anything else can go wrong.
        spent = pricing.cost(self.model, usage)
        self._budget.add(spent)
        if response.model != self.model:
            raise FatalRunError(f"asked for {self.model}, answered by {response.model}")
        if response.stop_reason != "end_turn":
            raise JudgeFailed("no_verdicts", f"stop reason {response.stop_reason}", spent)
        text = "".join(b.text for b in response.content if b.type == "text")
        try:
            verdicts = Verdicts.model_validate_json(text).verdicts
        except ValidationError as e:
            raise JudgeFailed("unparseable", text[:300], spent) from e
        if sorted(v.n for v in verdicts) != list(range(1, len(sentences) + 1)):
            raise JudgeFailed(
                "wrong_count", f"{len(verdicts)} verdicts for {len(sentences)} sentences", spent
            )
        return Judged(
            case_id=trajectory.case_id,
            rep=trajectory.rep,
            model=trajectory.model,
            judge_model=self.model,
            prompt_version=self.prompt_version,
            sentences=list(sentences),
            verdicts=sorted(verdicts, key=lambda v: v.n),
            usage=usage,
            cost_usd=spent,
        )


# --- a saved run -------------------------------------------------------------------------------


def summaries_in(run_dir: Path) -> list[Trajectory]:
    """The run's answered summary attempts, in a stable order."""
    found = [
        Trajectory.model_validate_json(path.read_text())
        for path in sorted((run_dir / "trajectories").glob("summary-*.json"))
    ]
    return [t for t in found if t.outcome == "answered" and t.answer and t.answer.text.strip()]


def read_judged(run_dir: Path) -> tuple[list[Judged], list[JudgeError]]:
    def lines(name: str) -> list[str]:
        path = run_dir / name
        return [line for line in path.read_text().splitlines() if line] if path.exists() else []

    return (
        [Judged.model_validate_json(line) for line in lines("judge.jsonl")],
        [JudgeError.model_validate_json(line) for line in lines("judge_errors.jsonl")],
    )


async def judge_run(
    judge: Judge,
    run_dir: Path,
    budget: Budget,
    progress: Callable[[Judged | JudgeError], None] | None = None,
) -> tuple[list[Judged], list[JudgeError]]:
    """Judge every summary in a run that has no verdicts yet, writing each as it arrives."""
    done = {(j.case_id, j.rep) for j in read_judged(run_dir)[0]}
    # Errors are retried, so only the latest attempt's failures are kept.
    (run_dir / "judge_errors.jsonl").write_text("")
    for trajectory in summaries_in(run_dir):
        if (trajectory.case_id, trajectory.rep) in done:
            continue
        where = f"{trajectory.case_id}, repetition {trajectory.rep + 1}"
        if not budget.room_for_another():
            budget.cut_short = f"before {where}"
            break
        assert trajectory.answer  # noqa: S101 - summaries_in only returns answered ones
        before = budget.spent_usd
        row: Judged | JudgeError
        try:
            row = await judge.judge(trajectory, split_sentences(trajectory.answer.text))
            name = "judge.jsonl"
        except OverBudget:
            budget.cut_short = f"before {where}"
            break
        except JudgeFailed as e:
            row = JudgeError(
                case_id=trajectory.case_id,
                rep=trajectory.rep,
                model=trajectory.model,
                failure=e.failure,
                detail=e.detail,
                cost_usd=e.cost_usd,
            )
            name = "judge_errors.jsonl"
        with (run_dir / name).open("a") as out:
            out.write(row.model_dump_json() + "\n")
        budget.largest_attempt_usd = max(budget.largest_attempt_usd, budget.spent_usd - before)
        if progress is not None:
            progress(row)
    return read_judged(run_dir)


def summarise(judged: Sequence[Judged], errors: Sequence[JudgeError]) -> dict[str, Any]:
    """Per judged model. The share is of factual sentences, so headings don't pad it."""
    everything: list[Judged | JudgeError] = [*judged, *errors]
    out: dict[str, Any] = {}
    for model in sorted({r.model for r in everything}):
        rows = [j for j in judged if j.model == model]

        def share(some: Sequence[Judged]) -> float | None:
            found = [v.verdict for j in some for v in j.verdicts]
            factual = [v for v in found if v != "not_factual"]
            return round(factual.count("supported") / len(factual), 3) if factual else None

        labels = [v.verdict for j in rows for v in j.verdicts]
        out[model] = {
            "summaries": len(rows),
            "sentences": len(labels),
            "factual_sentences": len(labels) - labels.count("not_factual"),
            "unsupported_sentences": labels.count("unsupported"),
            "supported_share": share(rows),
            "supported_share_by_rep": [
                share([j for j in rows if j.rep == rep]) for rep in sorted({j.rep for j in rows})
            ],
            "summaries_with_an_unsupported_sentence": sum(
                any(v.verdict == "unsupported" for v in j.verdicts) for j in rows
            ),
            "errors": sum(e.model == model for e in errors),
        }
    costs = [r.cost_usd for r in everything if r.cost_usd is not None]
    return {
        "judge_models": sorted({j.judge_model for j in judged}),
        "judge_prompt_version": sorted({j.prompt_version for j in judged}),
        "by_model": out,
        "judge_cost_usd": round(sum(costs), 4) if costs else None,
    }
