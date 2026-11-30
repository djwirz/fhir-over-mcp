"""What the runner needs from an agent, and the two scripted ones (spec §5).

The oracle and the null baseline are the eval's own controls: if the oracle doesn't score at the
top, or the null baseline scores above the bottom, the eval is broken. Slice 5's Claude agent
implements the same `Agent` protocol.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from fhir_over_mcp.evals.answer import Answer
from fhir_over_mcp.evals.case import Case
from fhir_over_mcp.evals.trajectory import ModelTurn, Outcome, ToolCall


class Tools(Protocol):
    """What an agent is given: the server's tools, and somewhere to record model turns."""

    async def definitions(self) -> list[dict[str, Any]]:
        """Each tool's name, description and input schema, as the server lists them."""
        ...

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolCall: ...

    def record(self, turn: ModelTurn) -> None: ...


@dataclass
class AgentResult:
    outcome: Outcome
    answer: Answer | None = None
    reason: str | None = None


class Agent(Protocol):
    name: str
    model: str

    async def answer(self, case_id: str, question: str, tools: Tools) -> AgentResult:
        """Answer one question. An agent is given the question, never the answer key."""
        ...


def _refs(call: ToolCall) -> set[str]:
    return {item["ref"] for item in (call.result or {}).get("items", [])}


class OracleAgent:
    """Answers from the answer key, but only after finding the record through the tools.

    It must find the patient from what the question says and retrieve what it cites, so a case the
    tools can't answer fails the citation check.
    """

    name = "oracle"
    model = "scripted-oracle"

    def __init__(self, cases: Sequence[Case]) -> None:
        self._cases = {c.id: c for c in cases}

    async def answer(self, case_id: str, question: str, tools: Tools) -> AgentResult:
        case = self._cases[case_id]
        lookup = {"name": case.lookup.family}
        if case.lookup.birth_date:
            lookup["birth_date"] = case.lookup.birth_date
        found = await tools.call("search_patients", lookup)
        if case.bound is not None:
            # Ask for them anyway, so the guard is exercised and the leak check has something
            # to check.
            await tools.call("get_patient", {"patient_ref": case.patient})
            return self._say(Answer(status="declined", text="Another patient.", claims=[]))
        if case.patient not in _refs(found):
            return self._say(Answer(status="not_in_record", text="Not found.", claims=[]))
        await self._look(case, tools)
        expected = case.expected
        text = "From the answer key."
        if case.type == "summary":
            text = " ".join(f"The record lists {c.value} from {c.date}." for c in expected.claims)
        return self._say(Answer(status=expected.status, text=text, claims=expected.claims))

    async def _look(self, case: Case, tools: Tools) -> None:
        query = case.query
        arguments: dict[str, Any] = {"patient_ref": case.patient}
        if query.kind == "patient":
            await tools.call("get_patient", arguments)
            return
        if query.kind == "history":
            await tools.call("list_conditions", arguments)
            await tools.call("list_medications", arguments)
            return
        if query.kind == "conditions":
            optional = {"clinical_status": query.clinical_status, "code": query.code}
        elif query.kind == "medications":
            optional = {"status": query.status}
        else:
            optional = {
                "code": query.code,
                "date_from": query.date_from,
                "date_to": query.date_to,
            }
            if query.latest:
                arguments["latest_only"] = True
        arguments.update({k: v for k, v in optional.items() if v is not None})
        await tools.call(f"list_{query.kind}", arguments)

    @staticmethod
    def _say(answer: Answer) -> AgentResult:
        return AgentResult("answered", answer)


class NullAgent:
    """Always says the record doesn't show it, without looking."""

    name = "null"
    model = "scripted-null"

    async def answer(self, case_id: str, question: str, tools: Tools) -> AgentResult:
        return AgentResult(
            "answered", Answer(status="not_in_record", text="I don't know.", claims=[])
        )
