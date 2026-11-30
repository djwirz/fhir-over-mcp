"""Fire one alert on purpose (spec §11.6): `drill.py fhir-errors|dropped|refused`.

    uv run --env-file ~/.fhir-over-mcp-otlp.env python scripts/drill.py refused

It runs the real server in this process against a FHIR server made up to misbehave, with
telemetry marked `deployment.environment=drill`, so the deployed server is never touched and
nothing in it needs a fault switch. It keeps going for a few minutes so the rule can see it.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

import anyio
import httpx
from mcp import Client

from fhir_over_mcp import telemetry
from fhir_over_mcp.config import FhirSettings
from fhir_over_mcp.server.app import build_server
from fhir_over_mcp.server.scope import PatientScope

BASE = "http://localhost:8080/fhir"  # never reached: the transport below answers
BOUND = "Patient/drill-bound"


def made_up(fault: str) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        if fault == "fhir-errors":
            return httpx.Response(503, json={"resourceType": "OperationOutcome"})
        # A search that hands back someone else's condition.
        stranger = {
            "resourceType": "Condition",
            "id": "drill",
            "subject": {"reference": "Patient/someone-else"},
            "code": {"text": "drill"},
        }
        bundle = {"resourceType": "Bundle", "entry": [{"resource": stranger}]}
        return httpx.Response(200, json=bundle)

    return httpx.MockTransport(answer)


async def drill(fault: str, minutes: float) -> None:
    scope = None if fault == "fhir-errors" else PatientScope(BOUND)
    server = build_server(
        FhirSettings(base_url=BASE, allowlist=[BASE]), scope=scope, transport=made_up(fault)
    )
    patient = "Patient/someone-else" if fault == "refused" else BOUND
    until = time.monotonic() + minutes * 60
    calls = 0
    async with Client(server) as client:
        while time.monotonic() < until:
            result = await client.call_tool("list_conditions", {"patient_ref": patient})
            calls += 1
            await anyio.to_thread.run_sync(telemetry.flush)
            print(f"call {calls}: {'error' if result.is_error else 'answered'}", flush=True)
            await anyio.sleep(30)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("fault", choices=["fhir-errors", "dropped", "refused"])
    parser.add_argument("--minutes", type=float, default=5)
    args = parser.parse_args()
    environ = {**os.environ, "DEPLOYMENT_ENVIRONMENT": "drill"}
    if not telemetry.setup(environ):
        print("OTEL_EXPORTER_OTLP_ENDPOINT isn't set: nothing would be sent", file=sys.stderr)
        return 2
    anyio.run(drill, args.fault, args.minutes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
