"""The alert rules agree with the code that feeds them and the runbook that explains them."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx
import pytest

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


def test_a_stack_is_found_from_its_name_or_any_address_on_it() -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    from alerts import stack_url  # type: ignore[import-not-found]

    want = "https://my-stack.grafana.net"
    for given in ("my-stack", " My-Stack.grafana.net ", f"{want}/a/grafana?x=1"):
        assert stack_url(given) == want
    for given in ("", "https://evil.example", "a b"):
        assert stack_url(given) is None


def test_only_the_address_line_is_taken_from_a_siblings_settings(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    from alerts import shared_stack

    settings = tmp_path / ".env.local"
    settings.write_text('OTHER_SECRET=nope\nGRAFANA_URL="https://my-stack.grafana.net/"\n')
    assert shared_stack([tmp_path / "missing", settings]) == "https://my-stack.grafana.net"
    settings.write_text("OTHER_SECRET=nope\n")
    assert shared_stack([settings]) is None


def test_a_refused_token_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import alerts

    for status, said in ((200, None), (401, "isn't valid"), (403, "Editor role")):
        monkeypatch.setattr(alerts.httpx, "get", lambda *a, s=status, **k: httpx.Response(s))
        why = alerts.rejection("https://x.grafana.net", "glsa_x")
        assert why is None if said is None else said in str(why)
