# 12. Which models are run, with what settings, and who starts a paid run

Date: 2026-11-29
Status: Accepted

## Context
[ADR 0006](0006-agent-harness-on-the-messages-api.md) settled the agent's loop and named the current Opus as the default, with a cheaper model beside it. Slice 5 has to fix the settings that make two runs comparable, and the spec left two questions open: which models to compare, and whether paid runs happen in CI (spec §13). The budget is a few dollars a month.

## Options considered
Models, at three repetitions of the case set:
1. **Opus and Haiku.** The strongest default against the cheapest, at an estimated ten to twenty dollars a run.
2. **Sonnet and Haiku.** An estimated five to ten dollars. No Opus score.
3. **All three.** The fullest table, at well over a few dollars.

Paid runs in CI:
1. **By hand only.**
2. **Opt-in by a label on a pull request**, which needs the API key stored in GitHub.

## Decision
- **Models:** `claude-sonnet-5-5` and `claude-haiku-5-5`. Dan chose option 2. This replaces ADR 0006's choice of Opus as the default agent; the rest of ADR 0006 stands.
- **Settings:** adaptive thinking, effort `medium` for both, set explicitly; prompt caching on; at most 16,000 output tokens per request and ten requests per question. Each row records the model that answered, the effort, and a hash of everything the model is told (system prompt, answer schema, tool descriptions).
- **No fallback model,** server-side or in the client. A response from another model stops the run.
- **Cost cap:** `--max-cost` is required. No attempt starts if one as dear as the dearest so far could pass the cap, and no request is made once it's spent. The summary says where a run was cut short.
- **Failures:** a refusal, `max_tokens` and the step limit are outcomes, each with its reason. API errors left after the SDK's retries go to `errors.jsonl`. Errors that would repeat on every attempt (a bad key, a bad request) stop the run.
- **Paid runs are started by hand.** CI keeps the oracle, null and replay checks.

## Why
Sonnet against Haiku answers a question someone choosing a model for this job would ask, and fits the budget. One effort level keeps the comparison to one difference. A fallback would score a model other than the one named. A paid run is rare and deliberate here, so a key in CI would be a standing risk for little use.

## Consequences
- The results say nothing about Opus. Running it later is a flag and a price entry.
- Prices are copied into `evals/pricing.py` with their date. If they change, costs and the cap are wrong until it's updated.
- The cap can be passed by at most about one request.
- Changing the prompt, a tool description, the effort or a model makes a new run that isn't directly comparable; the hashes show which it was.
- Eval runs don't test the key or the API path in CI. A fake API behind the real SDK covers the harness.
