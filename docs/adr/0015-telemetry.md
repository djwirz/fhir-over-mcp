# 15. Telemetry to the shared Grafana stack

Date: 2026-11-30
Status: Accepted

## Context
Spec §8 asks for one trace per eval case from model to tool to FHIR, a few metrics, structured logs and alerts (acceptance criteria 5 and 6). The owner already has a Grafana Cloud stack that two other projects use. The deployed server runs on Lambda, which freezes between requests ([ADR 0014](0014-deploying-the-server.md)).

## Options considered
Where it goes:
1. **The existing Grafana Cloud stack,** over OTLP.
2. **CloudWatch and X-Ray.** No new token, but AWS-specific code and a plainer trace view.

How spans are made:
1. **Auto-instrumentation libraries.** Traces every HTTP call, wanted or not, against free limits shared with other projects.
2. **The MCP SDK's own spans, and a few by hand** where spec §8 names them.

## Decision
- **Destination:** the existing stack, joined the way the other projects describe: everything carries `service.name` `fhir-over-mcp` and a `deployment.environment`, with an ingest token of this project's own. Alert rules live in this repo, in a folder of their own.
- **Off by default:** nothing is exported unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set. Tests and CI send nothing.
- **Spans:** the SDK's (client and server, with trace context passed over MCP), plus one per FHIR request, one per model call, and a root span per eval attempt. The Anthropic SDK's own spans are turned off: they carry organization and workspace ids, and an environment variable could make them carry prompts.
- **Metrics:** tool calls by tool and outcome and their duration, FHIR errors (not "not found"), guard events by kind, and an eval run's headline numbers.
- **Logs:** JSON lines over HTTP, staying in CloudWatch. On stdio they stay plain, which the eval harness reads for its checks.
- **On Lambda,** telemetry is flushed before each response ends.

## What it may hold
Tool names, outcomes, counts, timings, model names and token counts, run and case ids, and FHIR request URLs, which can include a synthetic patient's id or name. Never a token, a request header, tool arguments, a response body or a prompt.

## Why
It meets both criteria with no new account or cost, and the SDK already does the hard part of linking client and server. Hand-placed spans keep the volume to what was asked for.

## Consequences
- Telemetry leaves the AWS account for Grafana Cloud. All of it is about synthetic data.
- Flushing before the response adds the export's time to every deployed request.
- The ingest token is in the function's environment and a GitHub secret.
- Free limits and access are shared with the owner's other projects.
- If the project's data were ever real, URLs would have to come out of both spans and logs first.
