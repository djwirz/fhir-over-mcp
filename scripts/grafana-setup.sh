#!/usr/bin/env bash
# Run once, by a person: give this project its ingest token on the Grafana stack (ADR 0015).
# Checks the token works, then keeps it in a file only you can read (for local runs) and in
# GitHub (for the deploy). It's never printed.
set -euo pipefail
cd "$(dirname "$0")/.."
file="$HOME/.fhir-over-mcp-otlp.env"

echo "On the stack's OpenTelemetry tile: the OTLP endpoint, the instance ID, and a new token"
echo "made for fhir-over-mcp only."
# The token first: it can be copied only once, so nothing needs the clipboard before it.
read -r -s -p "Paste the token (glc_..., not shown): " token
echo
read -r -p "OTLP endpoint (https://otlp-gateway-....grafana.net/otlp): " endpoint
read -r -p "Instance ID (a number): " instance
endpoint=${endpoint%/}
[[ $endpoint =~ ^https://otlp-gateway-[a-z0-9-]+\.grafana\.net/otlp$ ]] ||
  { echo "that isn't a Grafana OTLP gateway address" >&2; exit 1; }
[[ $instance =~ ^[0-9]+$ ]] || { echo "the instance ID is a number" >&2; exit 1; }
[[ $token == glc_* ]] || { echo "the token should start glc_" >&2; exit 1; }

basic=$(printf '%s:%s' "$instance" "$token" | base64 | tr -d '\n')
# An empty export: proves the address and token without sending anything. The header goes in
# on stdin so it isn't visible in the process list.
status=$(printf 'header = "Authorization: Basic %s"\n' "$basic" |
  curl -s -o /dev/null -w '%{http_code}' -K - -H 'Content-Type: application/json' \
    -d '{"resourceSpans":[]}' "$endpoint/v1/traces")
[[ $status == 200 ]] || { echo "Grafana answered $status: check the three values" >&2; exit 1; }

(umask 077 && printf 'OTEL_EXPORTER_OTLP_ENDPOINT=%s\nOTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic%%20%s\n' \
  "$endpoint" "$basic" >"$file")
chmod 600 "$file"
gh variable set OTLP_ENDPOINT --body "$endpoint"
printf 'Authorization=Basic%%20%s' "$basic" | gh secret set OTLP_HEADERS
echo "Accepted by Grafana. Saved to $file and to GitHub; the next deploy sends telemetry."
