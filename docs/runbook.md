# Runbook

What to do when an alert emails you. The first three come from Grafana, from [ops/alerts.json](../ops/alerts.json) (folder `fhir-over-mcp`); the budget alert is AWS's own email. Each alert names the environment it came from: `production`, `drill` or `local`.

**Where to look**
- The server's logs: CloudWatch, log group `/aws/lambda/fhir-over-mcp` in `us-east-2`, one JSON object a line, kept 14 days.
- Traces and metrics: the Grafana stack, service `fhir-over-mcp`.
- Whether it's up: the badge in the README, or `MCP_TOKEN=$(cat ~/.fhir-over-mcp-token) uv run python scripts/smoke.py <url ending /mcp>`.

The drills ran one long-lived process each, so they didn't show how the rules read counts from many short-lived Lambda copies.

The counts behind the alerts are kept by each running copy since it started, and looked at over ten minutes. A copy that stays busy keeps its count, so an alert can outlast its cause by as long as that copy lives.

## FHIR requests are failing
**Means:** more than two requests to the FHIR server failed in about ten minutes. "Not found" doesn't count.
1. Is the sandbox up? `curl -sI https://r4.smarthealthit.org/metadata`.
2. In the logs, find the tool calls with `"outcome": "error"`, and the request lines near them for the status.
3. If the sandbox is down there's nothing to fix here: tool results already say the data couldn't be retrieved. Silence the alert until it's back.
4. If the sandbox is fine, check the function's `FHIR_BASE_URL` and what the last deploy changed.

## The scope guard dropped a record
**Means:** a FHIR search for the bound patient returned a record that couldn't be confirmed as theirs. It was withheld, so nothing leaked through the tool, but the FHIR server did something unexpected.
1. Treat it as a bug until shown otherwise. Find the `scope_guard` line with `"kind": "dropped"` in the logs; it names what was searched and the refs.
2. Fetch those resources from the FHIR server and look at their `subject`.
3. If the server returns other patients' records for a patient search, unbind or stop the deployment: delete the `MCP_PATIENT` variable, or delete the stack.

## The scope guard refused a request
**Means:** the deployed, bound server was asked for another patient. It refused before asking the FHIR server.
1. Find the `scope_guard` line with `"kind": "refused"`.
2. If it was you, or a client set up for the wrong patient, fix the client.
3. If you don't recognise it, someone has the token: replace it (see [deploy.md](deploy.md)) and redeploy.

## Budget
**Means:** AWS has emailed that the account's spend this month, before credits, passed half or all of the budget, or is forecast to.
1. Billing → Bills: which service? The budget covers every project in the account.
2. If it's this function, someone may be flooding the address. Delete the `fhir-over-mcp` stack to stop it, then replace the token before redeploying.

## Drills
Each Grafana alert is fired once on purpose with `scripts/drill.py`, which runs the real server on this machine against a made-up misbehaving FHIR server, marked `drill`.

| Alert | How it is fired | Fired |
|---|---|---|
| FHIR requests are failing | `drill.py fhir-errors` | 2026-11-30, about 19:51 UTC |
| The scope guard dropped a record | `drill.py dropped` | 2026-11-30, about 19:49 UTC |
| The scope guard refused a request | `drill.py refused` | 2026-11-30, about 19:49 UTC |
| Budget | A threshold below the month's spend | not fired |

The Grafana times are when the rule was seen firing in Grafana; the owner confirmed the alert emails arrived. The budget alarm exists but hasn't been fired: AWS compares spend with it only a few times a day, and the month it was made in ended that day, so there was no spend left to cross a lowered threshold.
