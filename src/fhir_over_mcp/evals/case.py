"""The shape of one eval case, as stored in `evals/cases.jsonl`."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from fhir_over_mcp.evals.answer import Claim, Status

CaseType = Literal[
    "fact", "list", "latest", "window", "classify", "absent", "out_of_scope", "summary"
]
QueryKind = Literal["patient", "conditions", "medications", "observations", "history"]


class Lookup(BaseModel):
    """What the question says about the patient: what a user would plausibly give."""

    model_config = ConfigDict(extra="forbid")

    given: str
    family: str
    birth_date: str | None


class Query(BaseModel):
    """Where in the record the answer lives. Used by the oracle and the hand check, not shown
    to an agent."""

    model_config = ConfigDict(extra="forbid")

    kind: QueryKind
    code: str | None = None
    clinical_status: str | None = None
    status: str | None = None
    codelist: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    latest: bool = False


class Expected(BaseModel):
    """The answer key. A claim's `refs` are every resource that supports it."""

    model_config = ConfigDict(extra="forbid")

    status: Status
    claims: list[Claim]


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    type: CaseType
    template: str
    question: str
    patient: str
    """The patient the question is about."""
    bound: str | None
    """Patient-context mode: the patient the server is bound to (out-of-scope cases only)."""
    lookup: Lookup
    query: Query
    expected: Expected
