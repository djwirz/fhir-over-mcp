"""The cohort as the bundle files have it: the only source of expected answers (invariant 6).

References are keyed `Type/<id>` with Synthea's ids, which the loader keeps (ADR 0010), so a ref
in an answer names the same resource here as on the server.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from synthetic_cohort import bundle_dir

Resource = dict[str, Any]


def ref_of(resource: Resource) -> str:
    return f"{resource['resourceType']}/{resource['id']}"


@dataclass
class PatientRecord:
    patient: Resource
    bundle: str
    conditions: list[Resource] = field(default_factory=list)
    medications: list[Resource] = field(default_factory=list)  # MedicationRequest
    observations: list[Resource] = field(default_factory=list)

    @property
    def ref(self) -> str:
        return ref_of(self.patient)

    @property
    def official_name(self) -> tuple[str, str]:
        """(first given name, family name) as recorded."""
        (name,) = [n for n in self.patient["name"] if n.get("use") == "official"]
        return name["given"][0], name["family"]

    @property
    def birth_date(self) -> str:
        return str(self.patient["birthDate"])


@dataclass
class Cohort:
    patients: dict[str, PatientRecord]
    resources: dict[str, Resource]
    owner: dict[str, str]  # resource ref -> patient ref; a Medication has no owner

    def medication_concept(self, request: Resource) -> Resource:
        """The CodeableConcept naming the drug, following a medicationReference if there is one."""
        if "medicationCodeableConcept" in request:
            concept: Resource = request["medicationCodeableConcept"]
            return concept
        linked: Resource = self.resources[request["medicationReference"]["reference"]]["code"]
        return linked


def read_cohort(bundles: Iterable[Resource], names: Iterable[str]) -> Cohort:
    """Build a `Cohort` from parsed patient bundles; bundles without one Patient are skipped."""
    patients: dict[str, PatientRecord] = {}
    resources: dict[str, Resource] = {}
    owner: dict[str, str] = {}
    for bundle, name in zip(bundles, names, strict=True):
        entries = [e for e in bundle.get("entry", []) if "resource" in e]
        found = [e["resource"] for e in entries if e["resource"]["resourceType"] == "Patient"]
        if len(found) != 1:
            continue
        # The files point at each other by `urn:uuid:`; rewrite those to `Type/<id>`.
        by_url = {e["fullUrl"]: ref_of(e["resource"]) for e in entries if "fullUrl" in e}
        record = PatientRecord(patient=found[0], bundle=name)
        patients[record.ref] = record
        lists = {
            "Condition": record.conditions,
            "MedicationRequest": record.medications,
            "Observation": record.observations,
        }
        for entry in entries:
            resource = entry["resource"]
            kind = resource["resourceType"]
            if kind not in ("Patient", "Medication", *lists):
                continue
            for key in ("subject", "medicationReference"):
                target = resource.get(key, {}).get("reference")
                if target in by_url:
                    resource = {**resource, key: {"reference": by_url[target]}}
            resources[ref_of(resource)] = resource
            if kind == "Medication":
                continue
            owner[ref_of(resource)] = record.ref
            if kind in lists:
                if resource["subject"]["reference"] != record.ref:
                    raise ValueError(f"{name}: {ref_of(resource)} is not this patient's")
                lists[kind].append(resource)
    return Cohort(patients, resources, owner)


def read_files(directory: Path) -> Cohort:
    paths = sorted(directory.glob("*.json"))
    return read_cohort((json.loads(p.read_text()) for p in paths), [p.name for p in paths])


@cache
def pinned_cohort() -> Cohort:
    return read_files(bundle_dir())
