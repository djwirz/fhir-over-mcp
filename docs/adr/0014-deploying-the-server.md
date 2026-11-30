# 14. Deploying the server

Date: 2026-11-30
Status: Accepted

## Context
Slice 6 deploys the server (spec §11.1, §11.4). Spec §13 left the host, what the deployed server reads and how access is controlled; [ADR 0009](0009-patient-context-mode.md) left patient-context mode over HTTP. There is one owner, little traffic, synthetic data, and a rule that a budget alarm exists before anything is deployed.

## Options considered
Host:
1. **AWS Lambda with a function URL.** Nothing runs when idle. The owner already uses it elsewhere.
2. **A small container host.** No adapter, but something running all the time, or a second cloud account.

Access:
1. **OAuth,** the MCP spec's own flow. Needs an authorization server.
2. **A bearer token.**

Where the token is kept:
1. **A secret store the function reads.** More permissions and code in the function.
2. **Only its SHA-256 is given to the function.** A long random token's hash can't be turned back.

Patient-context mode over HTTP:
1. **Per request,** chosen by a header. Not a boundary if the caller chooses it.
2. **Per token,** each mapped to a patient.
3. **Per deployment,** by a setting.

## Decision
- **Host:** Lambda (arm64) with a function URL, running the same server under uvicorn behind the AWS Lambda Web Adapter, from a zip. In `us-east-2`, a region of its own in this account. Two copies at most where the account's limit allows reserving them; logs kept 14 days.
- **Reads:** the public SMART Health IT sandbox. The eval stays on the pinned local cohort.
- **Transport:** Streamable HTTP, stateless, JSON responses, at `/mcp`.
- **Access:** a bearer token, checked before MCP sees a request and compared by hash in constant time. The function is given only the hash, and refuses to start without one. The token lives in the owner's file and a GitHub Actions secret, for the smoke test.
- **Host header:** any is accepted when deployed; loopback names only by default otherwise.
- **Scope:** per deployment, `MCP_PATIENT`.
- **Deploys:** a CI job on `main`, after every other job, using a role GitHub assumes with OIDC, limited to this stack and function. A person runs the bootstrap once; it creates that role and a monthly budget with email alerts (counted before credits, in `us-east-1`), and until it has run the job is skipped.

## Why
Lambda costs nothing idle and is expected to stay within its free allowance at this traffic. The data is public and synthetic, so a token is enough, and OAuth belongs to the next project, where SMART scopes make it worth it. Giving the function a hash means there's no secret in AWS to leak or to fetch. Per-deployment scope is the same thing `--patient` means locally.

## Consequences
- Anyone holding the token can read anything the sandbox holds. One token, no per-user identity, rotated by replacing it and redeploying.
- The function URL is public: requests without the token still invoke the function. This account may run only ten copies at once in a region, too few to reserve any, so that regional limit is the bound. The server has its own region so a flood can't starve the account's other functions.
- The account is on AWS's free plan, which can't be charged and ends in May 2027 (or when its credits run out). The deployed server stops then unless the account is upgraded.
- The budget covers the whole AWS account, not only this project.
- The server depends on a public sandbox that can be slow, change or be down; that shows as FHIR errors, and a deploy's smoke test can fail for it.
- The eval's results say nothing about the deployed server's data.
- Accepting any Host header gives up the SDK's DNS rebinding check, which guards servers on localhost and adds nothing in front of a token on a public address.
