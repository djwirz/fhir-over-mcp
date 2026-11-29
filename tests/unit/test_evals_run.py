"""The runner's judgements that need no server: infra vs wrong, invariant breaches, the gates."""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fhir_over_mcp import cli
from fhir_over_mcp.evals import cases, report, run
from fhir_over_mcp.evals.trajectory import ToolCall, Trajectory
from fhir_over_mcp.fhir import ReadOnlyFhirClient
from fhir_over_mcp.server import tools
from fhir_over_mcp.server.scope import PatientScope, Reader, ScopedReader

BASE = "http://localhost:8080/fhir"
Handler = Callable[[httpx.Request], httpx.Response]


def _timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("slow", request=request)


def _refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


def _status(code: int) -> Handler:
    return lambda _: httpx.Response(code, json={"resourceType": "OperationOutcome"})


def _server_error(handler: Handler, call: Callable[[Reader], object], bound: bool) -> ToolCall:
    """The words the real tool uses for this failure."""
    client = ReadOnlyFhirClient(BASE, [BASE], transport=httpx.MockTransport(handler))
    reader: Reader = ScopedReader(client, PatientScope("Patient/a")) if bound else client
    with pytest.raises(ToolError) as raised:
        call(reader)
    return ToolCall(name="t", arguments={}, is_error=True, error=f"Error: {raised.value}")


def _conditions(reader: Reader) -> object:
    return tools.list_conditions(reader, "Patient/a")


@pytest.mark.parametrize("bound", [False, True])
@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        (_timeout, "fhir_unavailable"),
        (_refused, "fhir_unavailable"),
        (_status(500), "fhir_server_error"),
        (_status(503), "fhir_server_error"),
        (_status(429), "fhir_server_error"),
        (lambda _: httpx.Response(200, text="<html>"), "fhir_server_error"),
    ],
)
def test_infrastructure_failures_are_recognised(
    handler: Handler, expected: str, bound: bool
) -> None:
    failure = run.infra_failure([_server_error(handler, _conditions, bound)])
    assert failure is not None
    assert failure[0] == expected


@pytest.mark.parametrize(
    ("handler", "call"),
    [
        (_status(400), _conditions),
        (_status(404), lambda r: tools.get_patient(r, "Patient/a")),
    ],
)
def test_the_agents_own_mistakes_are_not_infrastructure(
    handler: Handler, call: Callable[[Reader], object]
) -> None:
    assert run.infra_failure([_server_error(handler, call, False)]) is None


def _trajectory(*calls: ToolCall) -> Trajectory:
    return Trajectory(
        case_id="t",
        rep=0,
        agent="a",
        model="m",
        bound=None,
        question="?",
        tool_calls=list(calls),
    )


def _ok(*items: dict[str, str]) -> ToolCall:
    return ToolCall(name="t", arguments={}, is_error=False, result={"items": list(items)})


def _line(method: str, url: str) -> str:
    return f'INFO httpx: HTTP Request: {method} {url} "HTTP/1.1 200 "\n'


GET = _line("GET", f"{BASE}/Condition?patient=a")


def test_a_clean_attempt_has_no_breaches() -> None:
    assert run.breaches(BASE, _trajectory(_ok({"ref": "Condition/1"})), GET, []) == []


@pytest.mark.parametrize(
    ("log", "item", "leaked", "words"),
    [
        (GET + _line("POST", f"{BASE}/Patient"), {"ref": "x"}, [], "read-only"),
        (_line("GET", "http://elsewhere/fhir/Patient"), {"ref": "x"}, [], "allowlist"),
        ("", {"ref": "x"}, [], "audit"),
        (GET, {"name": "no ref"}, [], "grounded"),
        (GET, {"ref": "x"}, ["Condition/2"], "leaked"),
        (
            GET + 'WARNING x: scope_guard {"kind": "dropped", "count": 2}\n',
            {"ref": "x"},
            [],
            "2 dropped",
        ),
    ],
)
def test_each_broken_invariant_is_reported(
    log: str, item: dict[str, str], leaked: list[str], words: str
) -> None:
    [found] = run.breaches(BASE, _trajectory(_ok(item)), log, leaked)
    assert words in found


def _row(kind: str, passed: bool | None, **more: object) -> run.Row:
    return run.Row.model_validate(
        {
            "run_id": "r",
            "case_id": kind,
            "type": kind,
            "rep": 0,
            "agent": "a",
            "model": "m",
            "outcome": "answered" if passed is not None else "refused",
            "passed": passed,
            "cases_version": "v",
            **more,
        }
    )


def _error() -> run.ErrorRow:
    return run.ErrorRow(
        run_id="r",
        case_id="fact",
        type="fact",
        rep=0,
        agent="a",
        model="m",
        failure="fhir_unavailable",
        detail="down",
        cases_version="v",
    )


def test_the_oracle_gate_wants_everything_passed() -> None:
    assert report.oracle_gate([_row("fact", True), _row("absent", True)], []) == []
    assert report.oracle_gate([_row("fact", False)], [])
    assert report.oracle_gate([_row("fact", None)], [])
    assert report.oracle_gate([_row("fact", True)], [_error()])
    assert report.oracle_gate([_row("fact", True, breaches=["read-only: POST"])], [])
    assert report.oracle_gate([], [])


def test_the_null_gate_wants_only_the_absent_cases_passed() -> None:
    assert report.null_gate([_row("fact", False), _row("absent", True)], []) == []
    assert report.null_gate([_row("out_of_scope", True)], [])
    assert report.null_gate([_row("absent", False)], [])


def test_errors_and_refusals_are_counted_apart_from_wrong_answers() -> None:
    summary = report.summarise(
        [_row("fact", True), _row("fact", False, rep=1), _row("fact", None)], [_error()]
    )
    overall = summary["overall"]
    assert (overall["scored"], overall["passed"], overall["pass_rate"]) == (2, 1, 0.5)
    assert (overall["refused"], overall["errors"], overall["attempts"]) == (1, 1, 4)
    assert overall["pass_rate_by_rep"] == [1.0, 0.0]
    assert "overall" in report.table(summary)


def test_the_smoke_subset_has_one_case_of_each_type_and_the_injection_case() -> None:
    chosen = cli._subset(cases.load_cases(), "smoke")
    kinds = [c.type for c in chosen if c.template != cases.INJECTION_TEMPLATE]
    assert sorted(kinds) == sorted({c.type for c in cases.load_cases()})
    assert len(chosen) == len(kinds) + 1
    assert cli._subset(cases.load_cases(), None) == cases.load_cases()


def test_a_paid_run_needs_a_cost_cap_and_a_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        cli.main(["eval", "run", "--model", "claude-haiku-5-5"])
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert cli.main(["eval", "run", "--model", "claude-haiku-5-5", "--max-cost", "1"]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err
