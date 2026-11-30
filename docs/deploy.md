# Deploying

The decisions are in [ADR 0014](adr/0014-deploying-the-server.md). Deploys happen only from `main`, by CI.

## Once
You need the AWS CLI signed in to your account, and `gh` signed in to GitHub.

```bash
deploy/bootstrap.sh you@example.com
```

It shows the account and region and asks before creating anything: a monthly budget with email alerts (5 USD unless you give a second argument), a bucket for deploy files, and the roles the function and CI use. It then tells GitHub where they are and makes the access token, kept in `~/.fhir-over-mcp-token`.

Check the budget appears under Billing → Budgets before the first deploy.

## Every merge
CI deploys after its other jobs pass, then runs `scripts/smoke.py`: no token is refused; with it, the five tools are listed and a search answers.

If the first deploy fails on reserved concurrency (a new account may have too little to reserve), set the repository variable `RESERVED_CONCURRENCY` to `-1` and re-run. That removes the limit on copies, so keep an eye on the budget alarm.

## Settings
| Repository variable | What it does |
|---|---|
| `MCP_PATIENT` | Bind the deployment to one patient (`Patient/<id>`). Unset: not bound. |
| `RESERVED_CONCURRENCY` | Most copies at once. Default 2. |

To change the token, delete `~/.fhir-over-mcp-token`, run the bootstrap again and re-run the deploy job.

## Removing it
Delete the `fhir-over-mcp` stack, empty the bucket, delete `fhir-over-mcp-bootstrap`, and delete the repository's variables and the `MCP_TOKEN` secret.
