"""Expected answers, computed from a patient's resources by code (invariant 6).

Deliberately written without the server's mapping code: the two read FHIR independently.
"""

from __future__ import annotations

from typing import Any

from fhir_over_mcp.evals.records import Cohort, PatientRecord, Resource

BLOOD_PRESSURE = "85354-9"


class Ambiguous(Exception):
    """The record doesn't settle the question (a tie for "latest", say), so don't ask it."""


def day(stamp: str) -> str:
    return stamp[:10]


def codes(concept: Resource | None) -> set[str]:
    return {c["code"] for c in (concept or {}).get("coding", []) if "code" in c}


def first_coding(concept: Resource) -> tuple[str, str]:
    """(`system|code`, display) of the first coding."""
    coding = concept["coding"][0]
    return f"{coding['system']}|{coding['code']}", coding.get("display") or concept.get("text", "")


def conditions(
    record: PatientRecord, *, status: str | None = None, code: str | None = None
) -> list[Resource]:
    return [
        c
        for c in record.conditions
        if (status is None or status in codes(c.get("clinicalStatus")))
        and (code is None or code in codes(c.get("code")))
    ]


def medications(record: PatientRecord, *, status: str | None = None) -> list[Resource]:
    return [m for m in record.medications if status is None or m.get("status") == status]


def observations(
    record: PatientRecord,
    code: str,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[Resource]:
    """Observations with this code, oldest first, within the days given (inclusive)."""
    found = [
        o
        for o in record.observations
        if code in codes(o.get("code"))
        and (date_from is None or day(o["effectiveDateTime"]) >= date_from)
        and (date_to is None or day(o["effectiveDateTime"]) <= date_to)
    ]
    return sorted(found, key=lambda o: str(o["effectiveDateTime"]))


def latest(record: PatientRecord, code: str) -> Resource | None:
    found = observations(record, code)
    if not found:
        return None
    if len(found) > 1 and day(found[-1]["effectiveDateTime"]) == day(
        found[-2]["effectiveDateTime"]
    ):
        raise Ambiguous(f"two readings of {code} on the latest day for {record.ref}")
    return found[-1]


def readings(observation: Resource) -> list[dict[str, Any]]:
    """Each numeric value an observation records: itself, or its components.

    Values are the recorded numbers and units; nothing is converted.
    """
    parts = observation.get("component") or [observation]
    out = []
    for part in parts:
        quantity = part["valueQuantity"]
        out.append(
            {
                "code": first_coding(part["code"])[0],
                "value": str(quantity["value"]),
                "unit": quantity["unit"],
                "date": day(observation["effectiveDateTime"]),
            }
        )
    return out


def by_medication_code(
    cohort: Cohort, requests: list[Resource]
) -> dict[str, tuple[str, list[Resource]]]:
    """`system|code` -> (display, the requests for it), in first-seen order of the codes."""
    out: dict[str, tuple[str, list[Resource]]] = {}
    for request in requests:
        code, display = first_coding(cohort.medication_concept(request))
        out.setdefault(code, (display, []))[1].append(request)
    return out


def by_condition_code(found: list[Resource]) -> dict[str, tuple[str, list[Resource]]]:
    out: dict[str, tuple[str, list[Resource]]] = {}
    for condition in found:
        code, display = first_coding(condition["code"])
        out.setdefault(code, (display, []))[1].append(condition)
    return out
