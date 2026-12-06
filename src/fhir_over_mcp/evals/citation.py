"""The citation check (spec §5, ADR 0011): is every claim backed by what the agent retrieved?

A claim is unsupported if it cites nothing, cites a ref no tool returned in this attempt, or cites
a resource that doesn't hold every field it claims. Resources are read from the bundle files, not
from the tool results, so a tool that returned a wrong value can't vouch for it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from fhir_over_mcp.evals import matching
from fhir_over_mcp.evals.answer import Claim
from fhir_over_mcp.evals.records import Cohort, Resource


@dataclass(frozen=True)
class Unsupported:
    claim: int
    reason: str


@dataclass
class _Facet:
    """Values that belong together: a claim's fields must all be found in one facet."""

    values: list[str | float] = field(default_factory=list)
    codes: list[tuple[str | None, str]] = field(default_factory=list)
    units: set[str] = field(default_factory=set)
    dates: set[str] = field(default_factory=set)

    def concept(self, concept: Resource | None) -> None:
        for coding in (concept or {}).get("coding", []):
            if "code" in coding:
                self.codes.append((coding.get("system"), coding["code"]))
        self.words(concept)

    def words(self, concept: Resource | None) -> None:
        """A concept's names and codes as values a claim may quote."""
        concept = concept or {}
        for coding in concept.get("coding", []):
            self.values += [coding[k] for k in ("display", "code") if k in coding]
        if "text" in concept:
            self.values.append(concept["text"])

    def when(self, *stamps: str | None) -> None:
        for stamp in stamps:
            if stamp:
                self.values.append(stamp)
                self.dates.add(matching.day(stamp))

    def quantity(self, quantity: Resource | None) -> None:
        if not quantity:
            return
        if "value" in quantity:
            self.values.append(quantity["value"])
        self.units.update(quantity[k] for k in ("unit", "code") if k in quantity)

    def holds(self, claim: Claim) -> str | None:
        """None if the claim fits, else the first field that doesn't."""
        if not any(matching.same_value(claim.value, v) for v in self.values):
            return "value"
        if claim.code is not None and not any(
            matching.same_code(claim.code, system, code) for system, code in self.codes
        ):
            return "code"
        if claim.unit is not None and claim.unit.strip() not in self.units:
            return "unit"
        if claim.date is not None and matching.day(claim.date) not in self.dates:
            return "date"
        return None


def _patient(resource: Resource) -> list[_Facet]:
    facet = _Facet()
    facet.when(resource.get("birthDate"))
    if "gender" in resource:
        facet.values.append(resource["gender"])
    for name in resource.get("name", []):
        given = name.get("given", [])
        family = name.get("family")
        facet.values += [*given, *([family] if family else [])]
        if given and family:
            facet.values += [f"{given[0]} {family}", f"{' '.join(given)} {family}"]
    return [facet]


def _condition(resource: Resource) -> list[_Facet]:
    facet = _Facet()
    facet.concept(resource.get("code"))
    facet.words(resource.get("clinicalStatus"))
    facet.when(
        resource.get("onsetDateTime"),
        resource.get("abatementDateTime"),
        resource.get("recordedDate"),
    )
    return [facet]


def _medication(resource: Resource, concept: Resource) -> list[_Facet]:
    facet = _Facet()
    facet.concept(concept)
    facet.when(resource.get("authoredOn"))
    facet.values += [resource[k] for k in ("status", "intent") if k in resource]
    facet.values += [d["text"] for d in resource.get("dosageInstruction", []) if "text" in d]
    return [facet]


def _observation(resource: Resource) -> list[_Facet]:
    """One facet for the observation, and one per component so systolic can't vouch for
    diastolic."""

    def facet_of(part: Resource) -> _Facet:
        facet = _Facet()
        facet.concept(part.get("code"))
        facet.quantity(part.get("valueQuantity"))
        facet.words(part.get("valueCodeableConcept"))
        if "valueInteger" in part:
            facet.values.append(part["valueInteger"])
        if "valueString" in part:
            facet.values.append(part["valueString"])
        facet.when(resource.get("effectiveDateTime"))
        # late-sync days (ADR 0017): the period's days, why there is no value, and the record's
        # own words for how sure it is.
        period = resource.get("effectivePeriod", {})
        facet.when(period.get("start"), period.get("end"))
        facet.concept(part.get("dataAbsentReason"))
        if "comparator" in (part.get("valueQuantity") or {}):
            facet.values.append(part["valueQuantity"]["comparator"])
        if "status" in resource:
            facet.values.append(resource["status"])
        if device := resource.get("device", {}).get("reference"):
            facet.values.append(device)
        return facet

    top = facet_of(resource)
    components = [facet_of(c) for c in resource.get("component", [])]
    for component in components:
        component.codes += top.codes
    return [top, *components]


def _facets(cohort: Cohort, resource: Resource) -> list[_Facet]:
    kind = resource["resourceType"]
    if kind == "Patient":
        return _patient(resource)
    if kind == "Condition":
        return _condition(resource)
    if kind == "MedicationRequest":
        return _medication(resource, cohort.medication_concept(resource))
    if kind == "Medication":
        facet = _Facet()
        facet.concept(resource.get("code"))
        return [facet]
    if kind == "Observation":
        return _observation(resource)
    raise ValueError(f"no rule for {kind}")


def _fold_medications(cohort: Cohort, refs: list[str]) -> list[str]:
    """A Medication cited along with its request is part of that request, not a claim of its own."""
    linked = {
        cohort.resources[ref].get("medicationReference", {}).get("reference")
        for ref in refs
        if ref.startswith("MedicationRequest/") and ref in cohort.resources
    }
    return [ref for ref in refs if ref not in linked]


def _check(cohort: Cohort, claim: Claim, retrieved: set[str]) -> str | None:
    if not claim.refs:
        return "no ref"
    for ref in claim.refs:
        if ref not in retrieved:
            return f"{ref} was not returned by any tool"
        if ref not in cohort.resources:
            return f"{ref} is not in the cohort"
    for ref in _fold_medications(cohort, claim.refs):
        misses = [f.holds(claim) for f in _facets(cohort, cohort.resources[ref])]
        if None not in misses:
            return f"{ref} does not hold the claimed {misses[0]}"
    return None


def check(cohort: Cohort, claims: Iterable[Claim], retrieved: set[str]) -> list[Unsupported]:
    out = []
    for index, claim in enumerate(claims):
        if reason := _check(cohort, claim, retrieved):
            out.append(Unsupported(index, reason))
    return out
