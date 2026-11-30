"""The alert rules agree with the code that feeds them and the runbook that explains them."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = json.loads((ROOT / "ops" / "alerts.json").read_text())
RUNBOOK = (ROOT / "docs" / "runbook.md").read_text()


def _anchor(heading: str) -> str:
    return re.sub(r"[^a-z0-9 -]", "", heading.lower()).replace(" ", "-")


def test_every_rule_has_its_runbook_section() -> None:
    anchors = {_anchor(h) for h in re.findall(r"^## (.+)$", RUNBOOK, re.MULTILINE)}
    for rule in SPEC["rules"]:
        assert rule["runbook"] in anchors, rule["title"]
        assert f"| {rule['title']} |" in RUNBOOK


def test_every_rule_reads_a_counter_the_code_makes() -> None:
    code = (ROOT / "src" / "fhir_over_mcp" / "telemetry.py").read_text()
    made = {
        name.replace(".", "_") + "_total"
        for name in re.findall(r'create_counter\("([a-z_.]+)"\)', code)
    }
    for rule in SPEC["rules"]:
        [metric] = re.findall(r"(fhir_over_mcp_[a-z_]+)\{", rule["expr"])
        assert metric in made, rule["title"]
        assert 'job="fhir-over-mcp"' in rule["expr"]
