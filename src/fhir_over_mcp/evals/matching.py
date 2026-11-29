"""How two recorded values are compared (ADR 0011): exactly, after a little normalising."""

from __future__ import annotations

import re

_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:$|T)")
_SEMANTIC_TAG = re.compile(
    r" \((?:disorder|finding|situation|morphologic abnormality|procedure)\)$"
)


def text(value: str) -> str:
    """Case, spacing and SNOMED's trailing "(disorder)"-style tag don't matter."""
    squashed = " ".join(value.split()).casefold()
    return _SEMANTIC_TAG.sub("", squashed)


def same_value(claimed: str, recorded: str | float) -> bool:
    """Numbers as numbers, dates by day, anything else as normalised text."""
    if isinstance(recorded, int | float):
        try:
            return float(claimed.strip()) == float(recorded)
        except ValueError:
            return False
    if recorded_day := _DATE.match(recorded):
        claimed_day = _DATE.match(claimed.strip())
        return claimed_day is not None and claimed_day.group(1) == recorded_day.group(1)
    return text(claimed) == text(recorded)


def day(value: str) -> str:
    match = _DATE.match(value.strip())
    return match.group(1) if match else value.strip()


def bare_code(code: str) -> str:
    return code.strip().rsplit("|", 1)[-1]


def same_code(claimed: str, system: str | None, code: str) -> bool:
    """`system|code` must match both; a bare code matches whatever the system."""
    claimed = claimed.strip()
    if "|" in claimed:
        return claimed == f"{system}|{code}"
    return claimed == code
