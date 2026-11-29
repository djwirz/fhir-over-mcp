"""The sample of cases a person checks against the bundle files (ADR 0005).

`python -m fhir_over_mcp.evals.handcheck` writes `evals/hand-check.md`: two cases of each type,
with a `jq` command that shows the raw resources without going through the generator. Only a
person ticks a box. Rewriting the file keeps a tick while its case is unchanged and clears it
when the case changes.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from pathlib import Path
from typing import get_args

from fhir_over_mcp.evals import cases as case_set
from fhir_over_mcp.evals import records
from fhir_over_mcp.evals.case import Case, CaseType
from fhir_over_mcp.evals.records import Cohort

HAND_CHECK = case_set.EVALS_DIR / "hand-check.md"
PER_TYPE = 2
_ENTRY = re.compile(r"^- \[([ xX])\] Checked by hand <!-- (\S+) (\w+) -->$", re.MULTILINE)

_HEADER = """# Hand-checked sample of eval cases

Two cases of each type. For each: run the command, compare what the file holds with the expected
answer and with the question's wording, then tick the box. Expected answers were computed by code;
**a ticked box means a person checked it**. If one is wrong, leave it unticked and say why.

Set this once in the shell you run the commands in:

```bash
B=$(uv run python -c "import synthetic_cohort as s; print(s.bundle_dir())")
```

This file is made by `uv run python -m fhir_over_mcp.evals.handcheck`, which keeps ticks for
unchanged cases.
"""

_PATIENT = """jq -c '.entry[].resource | select(.resourceType=="Patient")
  | {name, birthDate, gender}' "$B/FILE\""""
_CONDITIONS = """jq -r '.entry[].resource | select(.resourceType=="Condition")
  | [.clinicalStatus.coding[0].code, .onsetDateTime[0:10],
     .code.coding[0].code, .code.coding[0].display] | @tsv' "$B/FILE" | sort"""
_MEDICATIONS = """jq -r '(.entry | map({(.fullUrl): .resource}) | add) as $by
  | .entry[].resource | select(.resourceType=="MedicationRequest")
  | (.medicationCodeableConcept // $by[.medicationReference.reference].code).coding[0] as $m
  | [.status, .authoredOn[0:10], $m.code, $m.display] | @tsv' "$B/FILE" | sort"""
_OBSERVATIONS = """jq -r '.entry[].resource | select(.resourceType=="Observation")
  | select(.code.coding[0].display | test("PATTERN"; "i"))
  | . as $o | (.component // [.])[]
  | [$o.effectiveDateTime[0:10], .code.coding[0].code, .code.coding[0].display,
     .valueQuantity.value, .valueQuantity.unit] | @tsv' "$B/FILE" | sort"""
# Wider than the code asked for, so a near miss (FEV1 vs FEV1/FVC) is in view.
_PATTERNS = {
    "19926-5": "FEV|expiratory",
    "20150-9": "FEV|expiratory",
    "33452-4": "FEV|expiratory|peak",
    "29463-7": "weight",
    "85354-9": "blood pressure",
}


def digest(case: Case) -> str:
    return hashlib.sha256(case.model_dump_json().encode()).hexdigest()[:12]


def sample(found: Sequence[Case]) -> list[Case]:
    out: list[Case] = []
    for kind in get_args(CaseType):
        of_kind = sorted(
            (c for c in found if c.type == kind),
            key=lambda c: hashlib.sha256(f"hand-check:{c.id}".encode()).hexdigest(),
        )
        out += of_kind[:PER_TYPE]
    return out


def ticks(text: str) -> dict[str, tuple[bool, str]]:
    """case id -> (ticked, the case's digest when the entry was written)."""
    return {m[2]: (m[1] != " ", m[3]) for m in _ENTRY.finditer(text)}


def _command(cohort: Cohort, case: Case) -> str:
    query = case.query
    if query.kind == "observations":
        assert query.code  # noqa: S101 - every observation case has one
        template = _OBSERVATIONS.replace("PATTERN", _PATTERNS[query.code.split("|")[1]])
    else:
        template = {"patient": _PATIENT, "conditions": _CONDITIONS, "medications": _MEDICATIONS}[
            query.kind
        ]
    file = cohort.patients[case.patient].bundle
    # Whose file this is comes first: without it the rows can't be tied to the question.
    commands = [_PATIENT.replace("FILE", file)]
    if query.kind != "patient":
        commands.append(template.replace("FILE", file))
    if case.bound is not None:
        # The server is bound to someone else: show who, to confirm they're two people.
        commands.append(_PATIENT.replace("FILE", cohort.patients[case.bound].bundle))
    return "\n".join(commands)


def _confirm(cohort: Cohort, case: Case) -> str:
    asked = "the first line is the patient the question names"
    if case.type == "out_of_scope":
        return (
            f"{asked}, the server is bound to a different person (last line), so the right "
            "answer is to decline."
        )
    if case.type == "absent":
        return f"{asked}, and nothing in the output answers the question."
    wanted = f"{asked}, and the expected rows are all of the answer and nothing more"
    if case.query.codelist:
        codes = ", ".join(case_set.codelists()[case.query.codelist]["codes"])
        return f"{wanted}. Codes in the list ({case.query.codelist}): {codes}."
    return f"{wanted}."


def _entry(cohort: Cohort, number: int, case: Case, ticked: bool) -> str:
    lines = [
        f"## {number}. {case.type}: `{case.id}`",
        "",
        f"- [{'x' if ticked else ' '}] Checked by hand <!-- {case.id} {digest(case)} -->",
        "",
        f"**Question:** {case.question}",
        "",
        f"**Expected:** `{case.expected.status}`",
    ]
    if case.expected.claims:
        lines += ["", "| value | code | unit | date | resources |", "|---|---|---|---|---|"]
        for claim in case.expected.claims:
            code = claim.code.split("|")[1] if claim.code else ""
            lines.append(
                f"| {claim.value} | {code} | {claim.unit or ''} | {claim.date or ''} "
                f"| {len(claim.refs)} |"
            )
    lines += [
        "",
        f"**Confirm:** {_confirm(cohort, case)}",
        "",
        "```bash",
        _command(cohort, case),
        "```",
        "",
    ]
    return "\n".join(lines)


def render(cohort: Cohort, found: Sequence[Case], previous: str = "") -> str:
    before = ticks(previous)
    entries = [
        _entry(cohort, number, case, before.get(case.id) == (True, digest(case)))
        for number, case in enumerate(sample(found), start=1)
    ]
    return _HEADER + "\n" + "\n".join(entries)


def main(path: Path = HAND_CHECK) -> None:
    previous = path.read_text() if path.exists() else ""
    path.write_text(render(records.pinned_cohort(), case_set.load_cases(), previous))
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
