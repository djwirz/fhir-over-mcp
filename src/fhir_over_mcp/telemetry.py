"""Traces, metrics and logs (spec §8, ADR 0015).

Nothing is exported unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set; the exporters read it and their
headers from the standard variables, so no token passes through this code. The instruments below
do nothing until then. Telemetry holds tool names, counts, timings and FHIR request URLs of
synthetic data: never a request's headers, a token or a response body.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import TracerProvider

SERVICE = "fhir-over-mcp"
FLUSH_MILLIS = 3000
# What a server started by the eval harness needs to report into the same traces.
PASSED_ON = (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_HEADERS",
    "DEPLOYMENT_ENVIRONMENT",
)

tracer = trace.get_tracer("fhir_over_mcp")
_meter = metrics.get_meter("fhir_over_mcp")
tool_calls = _meter.create_counter("fhir_over_mcp.tool.calls")
tool_seconds = _meter.create_histogram("fhir_over_mcp.tool.duration", unit="s")
fhir_errors = _meter.create_counter("fhir_over_mcp.fhir.errors")
guard_events = _meter.create_counter("fhir_over_mcp.guard.events")
eval_scores = _meter.create_gauge("fhir_over_mcp.eval.passed_share")
eval_counts = _meter.create_gauge("fhir_over_mcp.eval.attempts")
eval_cost = _meter.create_gauge("fhir_over_mcp.eval.cost_usd")

_providers: list[TracerProvider | MeterProvider] = []


def setup(environ: Mapping[str, str] = os.environ) -> bool:
    """Start exporting, if there is somewhere to export to. Safe to call twice."""
    if _providers:
        return True
    if not environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    instance = environ.get("AWS_LAMBDA_LOG_STREAM_NAME") or f"{socket.gethostname()}:{os.getpid()}"
    resource = Resource.create(
        {
            "service.name": SERVICE,
            "service.instance.id": instance,
            "deployment.environment": environ.get("DEPLOYMENT_ENVIRONMENT") or "local",
        }
    )
    traces = TracerProvider(resource=resource)
    # A short delay: a server on stdio is gone soon after its client is.
    traces.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(), schedule_delay_millis=500))
    readings = MeterProvider(
        resource=resource, metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())]
    )
    trace.set_tracer_provider(traces)
    metrics.set_meter_provider(readings)
    _providers.extend([traces, readings])
    return True


def flush() -> None:
    """Send what's waiting now: a function may be frozen as soon as it has answered."""
    for provider in _providers:
        provider.force_flush(FLUSH_MILLIS)


def passed_on(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    return {name: environ[name] for name in PASSED_ON if environ.get(name)}


# --- logs --------------------------------------------------------------------------------------


class JsonFormatter(logging.Formatter):
    """One JSON object a line, with the trace it belongs to. Extra `fields` are merged in."""

    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            line["trace_id"] = f"{context.trace_id:032x}"
            line["span_id"] = f"{context.span_id:016x}"
        line.update(getattr(record, "fields", {}))
        if record.exc_info and record.exc_info[0]:
            # The kind only: a message or traceback could quote what was being handled.
            line["error"] = record.exc_info[0].__name__
        return json.dumps(line, default=str)


# --- tool calls --------------------------------------------------------------------------------

_log = logging.getLogger("fhir_over_mcp.tools")


async def record_tool_calls(ctx: Any, call_next: Any) -> Any:
    """Server middleware: count, time and log each tool call. Arguments aren't recorded."""
    if ctx.method != "tools/call":
        return await call_next(ctx)
    tool = (ctx.params or {}).get("name")
    started = time.monotonic()
    outcome = "error"
    try:
        result = await call_next(ctx)
        failed = (
            result.get("isError")
            if isinstance(result, dict)
            else getattr(result, "is_error", False)
        )
        outcome = "error" if failed else "ok"
        return result
    finally:
        seconds = time.monotonic() - started
        # An unknown name is the caller's text: don't make a metric label of it.
        label = tool if tool in TOOL_NAMES else "unknown"
        tool_calls.add(1, {"tool": label, "outcome": outcome})
        tool_seconds.record(seconds, {"tool": label})
        _log.info(
            "tool call",
            extra={
                "fields": {
                    "tool": label,
                    "tool_call_id": str(ctx.request_id),
                    "outcome": outcome,
                    "seconds": round(seconds, 3),
                }
            },
        )


TOOL_NAMES = frozenset(
    {"search_patients", "get_patient", "list_conditions", "list_medications", "list_observations"}
)
