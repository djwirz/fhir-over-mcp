"""The server over Streamable HTTP (spec §10 protocol tests): a real socket, a fake FHIR server."""

from __future__ import annotations

import hashlib
import socket
import threading
import time
from collections.abc import Iterator

import httpx
import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from fhir_over_mcp.cli import main
from fhir_over_mcp.config import FhirSettings
from fhir_over_mcp.server import http
from fhir_over_mcp.server.app import build_server
from fhir_over_mcp.server.scope import PatientScope

pytestmark = pytest.mark.anyio

BASE = "http://fhir.test/fhir"
SETTINGS = FhirSettings(base_url=BASE, allowlist=[BASE])
TOKEN = "test-token-not-a-real-one-0123456789abcdef"  # noqa: S105
DIGEST = hashlib.sha256(TOKEN.encode()).hexdigest()
TOOLS = {
    "search_patients",
    "get_patient",
    "list_conditions",
    "list_medications",
    "list_observations",
}


class Served:
    def __init__(self, url: str) -> None:
        self.url = url
        self.fhir_requests: list[httpx.Request] = []


def _serve(scope: PatientScope | None = None) -> Iterator[Served]:
    served = Served("")

    def fhir(request: httpx.Request) -> httpx.Response:
        served.fhir_requests.append(request)
        patient = {"resourceType": "Patient", "id": "p1", "birthDate": "1990-01-02"}
        return httpx.Response(200, json=patient)

    server = build_server(SETTINGS, scope=scope, transport=httpx.MockTransport(fhir))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    app = http.build_http_app(server, DIGEST)
    runner = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=runner.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not runner.started:
        assert time.monotonic() < deadline, "the server didn't start"
        time.sleep(0.01)
    served.url = f"http://127.0.0.1:{port}{http.PATH}"
    try:
        yield served
    finally:
        runner.should_exit = True
        thread.join(timeout=10)
        sock.close()


@pytest.fixture
def served() -> Iterator[Served]:
    yield from _serve()


def _client(url: str, token: str | None = TOKEN) -> Client:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return Client(streamable_http_client(url, http_client=httpx2.AsyncClient(headers=headers)))


async def test_lists_the_tools_and_answers_with_refs(served: Served) -> None:
    async with _client(served.url) as client:
        listed = await client.list_tools()
        assert {t.name for t in listed.tools} == TOOLS
        result = await client.call_tool("get_patient", {"patient_ref": "Patient/p1"})
    assert not result.is_error
    assert result.structured_content
    assert result.structured_content["ref"] == "Patient/p1"
    assert {r.method for r in served.fhir_requests} == {"GET"}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token-wrong-token-wrong-token"},
        {"Authorization": TOKEN},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": "Bearer"},
        {"Authorization": f"Bearer {DIGEST}"},
    ],
)
async def test_without_the_token_nothing_happens(served: Served, headers: dict[str, str]) -> None:
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "get_patient", "arguments": {"patient_ref": "Patient/p1"}},
    }
    async with httpx.AsyncClient() as client:
        for method in ("POST", "GET", "DELETE"):
            reply = await client.request(method, served.url, json=call, headers=headers)
            assert reply.status_code == 401
            assert reply.json() == {"error": "unauthorized"}
    assert served.fhir_requests == []


async def test_an_unknown_host_header_is_refused(served: Served) -> None:
    async with httpx.AsyncClient() as client:
        reply = await client.post(
            served.url,
            headers={"Authorization": f"Bearer {TOKEN}", "Host": "elsewhere.example"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
    assert reply.status_code == 421


async def test_a_bound_deployment_refuses_another_patient() -> None:
    for served in _serve(PatientScope("Patient/p1")):
        async with _client(served.url) as client:
            result = await client.call_tool("get_patient", {"patient_ref": "Patient/p2"})
        assert result.is_error
        assert served.fhir_requests == []


def test_the_digest_comes_from_either_setting_and_is_required() -> None:
    assert http.token_digest({"MCP_TOKEN": TOKEN}) == DIGEST
    assert http.token_digest({"MCP_TOKEN_SHA256": DIGEST.upper()}) == DIGEST
    for environ in ({}, {"MCP_TOKEN": "short"}, {"MCP_TOKEN_SHA256": "not-a-digest"}):
        with pytest.raises(ValueError, match="MCP_TOKEN"):
            http.token_digest(environ)


@pytest.mark.parametrize(
    ("environ", "said"),
    [
        ({}, "set MCP_TOKEN_SHA256"),
        ({"MCP_TOKEN": TOKEN, "MCP_PATIENT": ""}, "--patient is"),
    ],
)
def test_serve_http_refuses_to_start(
    environ: dict[str, str],
    said: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in ("MCP_TOKEN", "MCP_TOKEN_SHA256", "MCP_PATIENT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    assert main(["serve", "--http"]) == 2
    err = capsys.readouterr().err
    assert said in err
    assert TOKEN not in err
