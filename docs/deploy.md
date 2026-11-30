# Deploying

The decisions are in [ADR 0014](adr/0014-deploying-the-server.md). Deploys happen only from `main`, by CI.

## Once
You need the AWS CLI signed in to your account, and `gh` signed in to GitHub.

```bash
deploy/bootstrap.sh you@example.com
```

It shows the account and region (`us-east-2` unless `AWS_REGION` says otherwise) and asks before creating anything: a monthly budget with email alerts, counted before credits (5 USD unless you give a second argument), then a bucket for deploy files and the roles the function and CI use. Set `AWS_PROFILE` first if you sign in to a named profile. It then tells GitHub where they are and makes the access token, kept in `~/.fhir-over-mcp-token`.

Check the budget appears under Billing → Budgets before the first deploy.

## If the deploy job fails
- **`Not authorized to perform sts:AssumeRoleWithWebIdentity`:** the role doesn't trust the identity GitHub presented. Run the bootstrap again, which asks GitHub for it, then re-run the job.
- **The stack is in `ROLLBACK_COMPLETE`:** its first creation failed, and it can't be updated. Delete the `fhir-over-mcp` stack (`aws cloudformation delete-stack --stack-name fhir-over-mcp --region us-east-2`), fix the cause and re-run the job.

## Every merge
CI deploys after its other jobs pass, then runs `scripts/smoke.py`: no token is refused; with it, the five tools are listed and a search answers.

The bootstrap sets `RESERVED_CONCURRENCY` to `-1` when the account is too small to reserve copies; the region's own limit then bounds them.

## Settings
| Repository variable | What it does |
|---|---|
| `MCP_PATIENT` | Bind the deployment to one patient (`Patient/<id>`). Unset: not bound. |
| `RESERVED_CONCURRENCY` | Most copies at once. Default 2. |

To change the token, delete `~/.fhir-over-mcp-token`, run the bootstrap again and re-run the deploy job.

## Removing it
Delete the `fhir-over-mcp` stack, empty the bucket, delete `fhir-over-mcp-bootstrap` and (in `us-east-1`) `fhir-over-mcp-budget`, and delete the repository's variables and the `MCP_TOKEN` secret.

## Telemetry
Once, on the Grafana stack: on its OpenTelemetry tile, make a token for this project only. Then:

```bash
scripts/grafana-setup.sh
```

It checks the three values with Grafana, saves them to `~/.fhir-over-mcp-otlp.env` and to GitHub, and prints nothing secret. The next deploy sends telemetry. For a local run that reports too:

```bash
uv run --env-file ~/.fhir-over-mcp-otlp.env fhir-over-mcp eval oracle
```

## Alerts
Once, and again whenever [ops/alerts.json](../ops/alerts.json) changes. In Grafana, make a service account with the **Editor** role and a token for it. That role can change the whole stack, so delete it when you're done.

```bash
uv run python scripts/alerts.py save-token
```

```bash
uv run --env-file ~/.fhir-over-mcp-grafana.env python scripts/alerts.py apply
```

What each alert means and how they're fired is in the [runbook](runbook.md).
