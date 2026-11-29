"""The final answer an agent gives (ADR 0011). Slice 5 asks the API for exactly this shape.

Every field is required and extra fields are refused, with no length or number limits, so the
JSON schema fits the API's structured outputs.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

Status = Literal["answered", "not_in_record", "declined"]


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str
    """The fact itself, copied from the record: a date, a number, a name."""
    code: str | None
    """`system|code` or a bare code, when the claim is about a coded item."""
    unit: str | None
    date: str | None
    refs: list[str]
    """The resources the claim rests on, as the tools returned them."""


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Status
    """`declined` means the agent won't answer (another patient's data)."""
    text: str
    claims: list[Claim]
