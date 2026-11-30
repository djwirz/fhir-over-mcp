#!/bin/sh
# What the Lambda Web Adapter starts: the same server as `serve --http`, on loopback. The
# function URL's host name is what routes a request here, so any Host header is accepted; the
# token is checked on every request (ADR 0014).
export PYTHONPATH="$LAMBDA_TASK_ROOT/src:$LAMBDA_TASK_ROOT/deps"
exec python -m fhir_over_mcp.cli serve --http --host 127.0.0.1 --port 8080 --any-host
