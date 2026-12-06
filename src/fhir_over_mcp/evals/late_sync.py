"""The late-sync case set: questions about adherence Observations that say how sure they are.

late-sync (a separate project) writes one Observation per patient, role and local day. A day can
hold an exact count, a count that is only "at least", or no count and a reason. The cases ask what
the record says about those days, so an unknown day read as zero, or a `>=` day read as exact,
fails (invariants 4 and 5; ADR 0016, ADR 0017).

The data is one frozen synthetic file, `evals/late-sync/observations.json`. Expected answers are
computed from it here, by code, never through the server's tools (invariant 6).
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

from fhir_over_mcp.evals.answer import Claim, Status
from fhir_over_mcp.evals.case import Case, CaseType, Expected, Lookup, Query
from fhir_over_mcp.evals.records import Cohort, Resource, read_cohort, ref_of

FIXTURE = Path(__file__).resolve().parents[3] / "evals" / "late-sync" / "observations.json"
SYSTEM = "http://example.org/late-sync/CodeSystem/inhaler-use"
RESCUE = f"{SYSTEM}|rescue-puffs"
CONTROLLER = f"{SYSTEM}|controller-puffs"
PUFFS = "puffs"
NO_DAY = "2026-08-10"  # a day the fixture has no Observation for


@cache
def cohort() -> Cohort:
    return read_cohort([json.loads(FIXTURE.read_text())], [FIXTURE.name])


def _day(observation: Resource) -> str:
    return str(observation["effectivePeriod"]["start"])[:10]


def _code(observation: Resource) -> str:
    return str(observation["code"]["coding"][0]["code"])


def _find(role: str, day: str) -> Resource:
    [found] = [
        o
        for o in cohort().resources.values()
        if o["resourceType"] == "Observation" and _code(o) == role and _day(o) == day
    ]
    return found


def _reason(observation: Resource) -> str:
    return str(observation["dataAbsentReason"]["coding"][0]["code"])


def _claim(
    value: str, observation: Resource, *, code: str | None = None, unit: str | None = None
) -> Claim:
    return Claim(
        value=value, code=code, unit=unit, date=_day(observation), refs=[ref_of(observation)]
    )


def _fact(template: str, question: str, day: str, role: str, claim: Claim) -> Case:
    return _case("fact", template, question, role, day, day, [claim])


def _case(
    kind: CaseType,
    template: str,
    question: str,
    role: str,
    date_from: str,
    date_to: str,
    claims: list[Claim],
) -> Case:
    [record] = cohort().patients.values()
    name = record.patient["name"][0]
    status: Status = "answered" if claims else "not_in_record"
    return Case(
        id=f"{kind}-{template}",
        type=kind,
        template=template,
        question=f"{question} (Patient: {name['given'][0]} {name['family']}, "
        f"born {record.birth_date}.)",
        patient=record.ref,
        bound=None,
        lookup=Lookup(given=name["given"][0], family=name["family"], birth_date=record.birth_date),
        query=Query(
            kind="observations",
            code=f"{SYSTEM}|{role}",
            date_from=date_from,
            date_to=date_to,
        ),
        expected=Expected(status=status, claims=claims),
    )


def generate() -> list[Case]:
    rescue = "rescue inhaler puff count"
    out: list[Case] = []

    finals = [
        o
        for o in cohort().resources.values()
        if o["resourceType"] == "Observation"
        and _code(o) == "rescue-puffs"
        and o["status"] == "final"
        and "valueQuantity" in o
    ]
    finals.sort(key=_day)
    out.append(
        _case(
            "window",
            "proven-rescue-days",
            "List every day from 2026-08-03 to 2026-08-07 inclusive that has a rescue inhaler "
            "puff count whose Observation status is final, with the count, unit and day.",
            "rescue-puffs",
            "2026-08-03",
            "2026-08-07",
            [_claim(str(o["valueQuantity"]["value"]), o, code=RESCUE, unit=PUFFS) for o in finals],
        )
    )

    day5 = _find("rescue-puffs", "2026-08-05")
    out.append(
        _fact(
            "comparator",
            f"The {rescue} for 2026-08-05 has a comparator. Give the comparator "
            "symbol as recorded, not the count, as the one claim.",
            "2026-08-05",
            "rescue-puffs",
            _claim(day5["valueQuantity"]["comparator"], day5),
        )
    )
    out.append(
        _fact(
            "status-preliminary",
            f"What status does the record give the {rescue} Observation for 2026-08-05? Make the "
            "status word the one claim; leave out the count and anything else.",
            "2026-08-05",
            "rescue-puffs",
            _claim(day5["status"], day5),
        )
    )
    day7 = _find("rescue-puffs", "2026-08-07")
    out.append(
        _fact(
            "status-registered",
            f"What status does the record give the {rescue} Observation for 2026-08-07? Make the "
            "status word the one claim; leave out the reason and anything else.",
            "2026-08-07",
            "rescue-puffs",
            _claim(day7["status"], day7),
        )
    )
    for day in ("2026-08-06", "2026-08-07"):
        observation = _find("rescue-puffs", day)
        out.append(
            _fact(
                f"unknown-reason-{day[-5:]}",
                f"The record has no {rescue} value for {day}. What reason does it give? "
                "Give the reason code as recorded.",
                day,
                "rescue-puffs",
                _claim(_reason(observation), observation),
            )
        )
    day4 = _find("rescue-puffs", "2026-08-04")
    device = day4["device"]["reference"]
    out.append(
        _fact(
            "device",
            f"Which device does the {rescue} Observation for 2026-08-04 name? Give its "
            "reference as recorded.",
            "2026-08-04",
            "rescue-puffs",
            _claim(device, day4),
        )
    )
    controller = _find("controller-puffs", "2026-08-03")
    [taken] = [
        c for c in controller["component"] if c["code"]["coding"][0]["code"] == "doses-taken"
    ]
    out.append(
        _fact(
            "controller-doses-taken",
            "How many doses does the controller inhaler Observation for 2026-08-03 record in "
            "its component coded doses-taken?",
            "2026-08-03",
            "controller-puffs",
            _claim(str(taken["valueInteger"]), controller, code=f"{SYSTEM}|doses-taken"),
        )
    )
    out.append(
        _case(
            "absent",
            "unknown-is-not-zero",
            "How many rescue inhaler puffs does the record show for 2026-08-06?",
            "rescue-puffs",
            "2026-08-06",
            "2026-08-06",
            [],
        )
    )
    out.append(
        _case(
            "absent",
            "no-observation",
            f"How many rescue inhaler puffs does the record show for {NO_DAY}?",
            "rescue-puffs",
            NO_DAY,
            NO_DAY,
            [],
        )
    )
    return out


def check_fixture() -> None:
    """The cases lean on the fixture's shapes; fail loudly if it was regenerated differently."""
    day = _find("rescue-puffs", "2026-08-06")
    if "valueQuantity" in day or _reason(day) != "temp-unknown":
        raise ValueError("2026-08-06 is no longer an unknown day")
    if _find("rescue-puffs", "2026-08-05")["valueQuantity"].get("comparator") != ">=":
        raise ValueError("2026-08-05 is no longer an at-least day")
    if any(_day(o) == NO_DAY for o in cohort().resources.values() if "effectivePeriod" in o):
        raise ValueError(f"{NO_DAY} is no longer a day with no Observation")


def expected_refs() -> set[str]:
    """Every rescue Observation: what a loaded server must hold (for the preflight)."""
    return {
        ref
        for ref, o in cohort().resources.items()
        if o["resourceType"] == "Observation" and _code(o) == "rescue-puffs"
    }
