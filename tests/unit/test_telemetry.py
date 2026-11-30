"""What telemetry records, and what it must never hold (spec §8, ADR 0015). Nothing is exported:
spans and readings are kept in memory."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

import anthropic
import httpx
import httpx2
import pytest
from mcp import Client
from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from starlette.types import Message, Receive, Scope, Send

from fhir_over_mcp import telemetry
from fhir_over_mcp.config import FhirSettings
from fhir_over_mcp.evals import claude_agent
from fhir_over_mcp.server import http
from fhir_over_mcp.server.app import build_server
from fhir_over_mcp.server.scope import PatientScope

pytestmark = pytest.mark.anyio

BASE = "http://fhir.test/fhir"
SETTINGS = FhirSettings(base_url=BASE, allowlist=[BASE])

# The global providers can be set once in a process, so they're set here for every test below.
SPANS = InMemorySpanExporter()
READINGS = InMemoryMetricReader()
_traces = TracerProvider()
_traces.add_span_processor(SimpleSpanProcessor(SPANS))
trace.set_tracer_provider(_traces)
metrics.set_meter_provider(MeterProvider(metric_readers=[READINGS]))


@pytest.fixture(autouse=True)
def _clear() -> None:
    SPANS.clear()


def _total(name: str, **labels: str) -> float:
    data = READINGS.get_metrics_data()
    found = 0.0
    for resource in data.resource_metrics if data else []:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if metric.name != name:
                    continue
                for point in metric.data.data_points:
                    if labels.items() <= dict(point.attributes or {}).items():
                        found += getattr(point, "value", getattr(point, "count", 0))
    return found


async def _call(
    status: int, tool: str = "get_patient", scope: PatientScope | None = None, **arguments: Any
) -> bool:
    def fhir(request: httpx.Request) -> httpx.Response:
        body = {"resourceType": "Patient", "id": "p1", "birthDate": "1990-01-02"}
        return httpx.Response(status, json=body)

    server = build_server(SETTINGS, scope=scope, transport=httpx.MockTransport(fhir))
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments or {"patient_ref": "Patient/p1"})
    return bool(result.is_error)


def _span(prefix: str) -> ReadableSpan:
    return next(s for s in SPANS.get_finished_spans() if s.name.startswith(prefix))


async def test_a_tool_call_and_its_fhir_request_are_one_trace() -> None:
    assert not await _call(200)
    fhir = _span("FHIR GET")
    tool = _span("tools/call get_patient")
    assert fhir.context
    assert tool.context
    assert fhir.context.trace_id == tool.context.trace_id
    attributes = dict(fhir.attributes or {})
    assert attributes["url.full"] == f"{BASE}/Patient/p1"
    assert attributes["http.response.status_code"] == 200
    everything = " ".join(str(dict(s.attributes or {})) for s in SPANS.get_finished_spans())
    assert "1990-01-02" not in everything


@pytest.mark.parametrize(
    ("status", "outcome", "errors"), [(200, "ok", 0), (500, "error", 1), (404, "error", 0)]
)
async def test_calls_and_fhir_errors_are_counted(status: int, outcome: str, errors: int) -> None:
    calls = _total("fhir_over_mcp.tool.calls", tool="get_patient", outcome=outcome)
    failed = _total("fhir_over_mcp.fhir.errors")
    await _call(status)
    assert _total("fhir_over_mcp.tool.calls", tool="get_patient", outcome=outcome) == calls + 1
    # Not found is an answer; only a failure to get one counts.
    assert _total("fhir_over_mcp.fhir.errors") == failed + errors


async def test_a_made_up_tool_name_is_not_made_into_a_label() -> None:
    before = _total("fhir_over_mcp.tool.calls", tool="unknown")
    await _call(200, tool="drop_everything")
    assert _total("fhir_over_mcp.tool.calls", tool="unknown") == before + 1
    assert _total("fhir_over_mcp.tool.calls", tool="drop_everything") == 0


async def test_guard_events_are_counted_by_kind() -> None:
    before = _total("fhir_over_mcp.guard.events", kind="refused")
    assert await _call(200, scope=PatientScope("Patient/p2"))
    assert _total("fhir_over_mcp.guard.events", kind="refused") == before + 1


async def test_the_tool_log_line_has_no_arguments(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="fhir_over_mcp.tools"):
        await _call(200, tool="search_patients", name="Zzyzx")
    [record] = [r for r in caplog.records if r.name == "fhir_over_mcp.tools"]
    line = json.loads(telemetry.JsonFormatter().format(record))
    assert line["tool"] == "search_patients"
    assert line["outcome"] in ("ok", "error")
    assert line["seconds"] >= 0
    assert "Zzyzx" not in json.dumps(line)


def test_a_log_line_is_json_with_its_trace_and_without_a_traceback() -> None:
    with telemetry.tracer.start_as_current_span("x"):
        try:
            raise ValueError("secret-in-a-message")
        except ValueError:
            record = logging.getLogger("t").makeRecord(
                "t",
                logging.ERROR,
                __file__,
                1,
                "failed %s",
                ("here",),
                sys.exc_info(),
            )
        line = telemetry.JsonFormatter().format(record)
    parsed = json.loads(line)
    assert parsed["message"] == "failed here"
    assert parsed["error"] == "ValueError"
    assert len(parsed["trace_id"]) == 32
    assert "secret-in-a-message" not in line


def test_nothing_is_set_up_without_somewhere_to_send_it() -> None:
    assert telemetry.setup({}) is False
    assert telemetry.passed_on({"OTHER": "x"}) == {}
    assert telemetry.passed_on({"OTEL_EXPORTER_OTLP_ENDPOINT": "e", "X": "y"}) == {
        "OTEL_EXPORTER_OTLP_ENDPOINT": "e"
    }


async def test_telemetry_is_sent_before_the_response_ends() -> None:
    order: list[str] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"x"})

    async def receive() -> Message:
        return {"type": "http.request"}

    async def send(message: Message) -> None:
        order.append(message["type"])

    wrapped = http.FlushTelemetry(app, lambda: order.append("flush"))
    await wrapped({"type": "http"}, receive, send)
    assert order == ["http.response.start", "flush", "http.response.body"]


async def test_the_sdks_own_spans_are_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    # Even if the environment asks for content.
    monkeypatch.setenv("ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE", "content")

    def reply(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(400, json={"type": "error", "error": {"type": "x", "message": "x"}})

    client = claude_agent.api_client().with_options(
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(reply))
    )
    with pytest.raises(anthropic.BadRequestError):
        await client.messages.create(
            model="m", max_tokens=1, messages=[{"role": "user", "content": "hi"}]
        )
    assert not [s for s in SPANS.get_finished_spans() if s.name.startswith("anthropic")]
