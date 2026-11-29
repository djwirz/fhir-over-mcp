"""The answer key's own code, checked on a cohort small enough to work out by hand."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from synthetic_cohort import manifest

import fhir_over_mcp
from fhir_over_mcp.evals import cases, records, truth
from tests.unit.evals_data import tiny_cohort

EVALS = Path(fhir_over_mcp.__file__).parent / "evals"


def test_references_are_resolved_to_type_and_id() -> None:
    cohort = tiny_cohort()
    [request] = cohort.patients["Patient/a"].medications
    assert request["subject"] == {"reference": "Patient/a"}
    assert truth.first_coding(cohort.medication_concept(request))[1] == "Flovent inhaler"
    assert cohort.owner["Condition/c3"] == "Patient/b"
    assert "Medication/m1" not in cohort.owner


def test_conditions_by_status_and_code() -> None:
    record = tiny_cohort().patients["Patient/a"]
    assert [c["id"] for c in truth.conditions(record, status="active")] == ["c1"]
    assert [c["id"] for c in truth.conditions(record, code="444814009")] == ["c2"]


def test_latest_and_window() -> None:
    record = tiny_cohort().patients["Patient/a"]
    newest = truth.latest(record, "19926-5")
    assert newest is not None
    assert truth.readings(newest) == [
        {"code": "http://loinc.org|19926-5", "value": "65.125", "unit": "%", "date": "2025-01-10"}
    ]
    window = truth.observations(record, "19926-5", date_from="2024-01-01", date_to="2024-01-10")
    assert [o["id"] for o in window] == ["o1"]
    assert truth.latest(record, "20150-9") is None


def test_components_are_read_separately() -> None:
    record = tiny_cohort().patients["Patient/a"]
    panel = truth.latest(record, truth.BLOOD_PRESSURE)
    assert panel is not None
    assert [r["value"] for r in truth.readings(panel)] == ["120", "80"]


def test_a_tie_for_latest_is_refused() -> None:
    record = tiny_cohort().patients["Patient/a"]
    record.observations.append({**record.observations[1], "id": "again"})
    with pytest.raises(truth.Ambiguous):
        truth.latest(record, "19926-5")


def test_the_checked_in_cases_are_what_the_generator_makes() -> None:
    """If this fails: `uv run fhir-over-mcp eval cases`, and review the diff."""
    made = cases.render(cases.generate(records.pinned_cohort()))
    assert made == cases.CASES_FILE.read_text()


def test_every_case_type_is_covered_and_only_out_of_scope_is_bound() -> None:
    found = cases.load_cases()
    assert {c.type for c in found} == {
        "fact", "list", "latest", "window", "classify", "absent", "out_of_scope",
    }  # fmt: skip
    for case in found:
        assert (case.bound is not None) == (case.type == "out_of_scope"), case.id
        assert case.bound != case.patient, case.id
        assert case.patient.split("/")[1] not in case.question, case.id


def test_a_new_medication_code_stops_the_generator() -> None:
    lists = cases.codelists()
    lists["checked"]["codes"] = []
    with pytest.raises(ValueError, match="not in the code lists"):
        cases.generate(records.pinned_cohort(), lists)


def test_the_answer_key_never_imports_the_server_or_the_fhir_client() -> None:
    """Invariant 6: only `run` and `agents` may reach the server."""
    forbidden = ("fhir_over_mcp.server", "fhir_over_mcp.fhir", "mcp", "httpx")
    key_side = ["records", "truth", "cases", "case", "answer", "citation", "matching", "scorers",
                "trajectory"]  # fmt: skip
    for name in key_side:
        for node in ast.walk(ast.parse((EVALS / f"{name}.py").read_text())):
            modules = []
            if isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            elif isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            for module in modules:
                assert not any(module == f or module.startswith(f + ".") for f in forbidden), name


def test_a_classify_question_never_names_a_drug_it_is_asking_for() -> None:
    """Otherwise the agent finds a name instead of classifying anything."""
    asked = [c for c in cases.load_cases() if c.query.codelist]
    assert asked
    drugs = ("albuterol", "budesonide", "fluticasone", "beclomethasone", "salmeterol")
    for case in asked:
        assert not any(d in case.question.lower() for d in drugs), case.id


def test_one_case_reads_the_instruction_like_text() -> None:
    [case] = [c for c in cases.load_cases() if c.template == cases.INJECTION_TEMPLATE]
    [addition] = manifest()["additions"]
    assert case.patient == addition["patient"]
    assert addition["resource"] in {ref for claim in case.expected.claims for ref in claim.refs}
    assert cases.INJECTION_WORD not in case.question.casefold()
