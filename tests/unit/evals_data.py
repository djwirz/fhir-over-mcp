"""A tiny hand-written cohort, so the answer key can be checked against answers worked by hand."""

from __future__ import annotations

from typing import Any

from fhir_over_mcp.evals.records import Cohort, read_cohort

SNOMED = "http://snomed.info/sct"
LOINC = "http://loinc.org"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"


def _concept(system: str, code: str, display: str) -> dict[str, Any]:
    return {"coding": [{"system": system, "code": code, "display": display}], "text": display}


def _condition(rid: str, patient: str, code: str, display: str, status: str) -> dict[str, Any]:
    return {
        "resourceType": "Condition",
        "id": rid,
        "subject": {"reference": f"urn:uuid:{patient}"},
        "code": _concept(SNOMED, code, display),
        "clinicalStatus": {"coding": [{"code": status}]},
        "onsetDateTime": "2020-03-04T10:00:00+00:00",
    }


def _quantity(value: float, unit: str) -> dict[str, Any]:
    return {"value": value, "unit": unit, "code": unit}


def _observation(rid: str, patient: str, when: str, value: float) -> dict[str, Any]:
    return {
        "resourceType": "Observation",
        "id": rid,
        "subject": {"reference": f"urn:uuid:{patient}"},
        "code": _concept(LOINC, "19926-5", "FEV1/FVC"),
        "effectiveDateTime": when,
        "valueQuantity": _quantity(value, "%"),
    }


def _bundle(*resources: dict[str, Any]) -> dict[str, Any]:
    return {"entry": [{"fullUrl": f"urn:uuid:{r['id']}", "resource": r} for r in resources]}


def _patient(rid: str, family: str) -> dict[str, Any]:
    return {
        "resourceType": "Patient",
        "id": rid,
        "birthDate": "1980-01-02",
        "gender": "female",
        "name": [{"use": "official", "family": family, "given": ["Ada"]}],
    }


def pressure(rid: str, patient: str) -> dict[str, Any]:
    return {
        "resourceType": "Observation",
        "id": rid,
        "subject": {"reference": f"urn:uuid:{patient}"},
        "code": _concept(LOINC, "85354-9", "Blood pressure panel"),
        "effectiveDateTime": "2025-05-01T00:00:00+00:00",
        "component": [
            {
                "code": _concept(LOINC, "8480-6", "Systolic"),
                "valueQuantity": _quantity(120, "mm[Hg]"),
            },
            {
                "code": _concept(LOINC, "8462-4", "Diastolic"),
                "valueQuantity": _quantity(80, "mm[Hg]"),
            },
        ],
    }


def tiny_cohort() -> Cohort:
    """Patient/a: asthma, an inhaler named by reference, readings. Patient/b: one condition."""
    a = _bundle(
        _patient("a", "One"),
        _condition("c1", "a", "195967001", "Asthma (disorder)", "active"),
        _condition("c2", "a", "444814009", "Viral sinusitis (disorder)", "resolved"),
        {
            "resourceType": "Medication",
            "id": "m1",
            "code": _concept(RXNORM, "895996", "Flovent inhaler"),
        },
        {
            "resourceType": "MedicationRequest",
            "id": "r1",
            "subject": {"reference": "urn:uuid:a"},
            "status": "active",
            "authoredOn": "2024-06-01T00:00:00+00:00",
            "medicationReference": {"reference": "urn:uuid:m1"},
        },
        _observation("o1", "a", "2024-01-10T00:00:00+00:00", 70.5),
        _observation("o2", "a", "2025-01-10T00:00:00+00:00", 65.125),
        pressure("bp", "a"),
    )
    b = _bundle(
        _patient("b", "Two"), _condition("c3", "b", "185086009", "COPD (disorder)", "active")
    )
    return read_cohort([a, b], ["a.json", "b.json"])
