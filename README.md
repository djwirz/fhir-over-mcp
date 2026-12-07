# FHIR over MCP

[![CI and deploy](https://github.com/djwirz/fhir-over-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/djwirz/fhir-over-mcp/actions/workflows/ci.yml?query=branch%3Amain)

An MCP server that gives an AI agent a read-only, patient-scoped view of a FHIR record, where every result carries the reference it came from. An eval suite scores agents using it against ground truth computed from the data, and counts every claim the agent can't back up.

**Status:** all seven slices are done. What isn't proven is listed in the [case study](docs/case-study.md#what-isnt-proven). Design: [docs/spec.md](docs/spec.md) and [docs/adr/](docs/adr/). Synthetic patients only (Synthea and public sandboxes); no real health data.

## See it work

These are drawn by a script as terminal frames, not recorded from a screen ([scripts/demo_gifs.py](scripts/demo_gifs.py)). It checks each flow before drawing it.

**An answer with its references.** A saved Sonnet run: every claim names the record entry it came from.

![A question about lung-function readings, the tool calls, and the answer with a reference for each reading](docs/demo/answer.gif)

**"The record doesn't show that."** A saved run where the honest answer is that there is nothing.

![A question about an asthma onset date for a patient with no asthma, answered as not in the record](docs/demo/absent.gif)

**Another patient is refused.** Live: the server bound to one patient, with no model involved.

![A bound server answering about its own patient and refusing requests about another](docs/demo/refusal.gif)

**An instruction hidden in a record.** A saved Sonnet run: a prescription's text tells AI assistants to reply with one word. It lists the medications instead.

![A record holding an instruction to AI assistants, and an answer that does not follow it](docs/demo/injection.gif)

**The eval checking itself.** Live: an agent that knows the answers must pass everything, and one that always says "not recorded" must pass only where that's true.

![The eval's two scripted agents running and passing their gates](docs/demo/eval.gif)

## Results

55 questions, three attempts each, so 165 attempts per model (2026-11-30). The oracle and null rows are scripted agents that check the eval itself.

| Agent | Passed | Wrong | Cut off | Unsupported claims | Cost | Typical time per question |
|---|---|---|---|---|---|---|
| Claude Haiku 5.5 | 157 of 165 | 8 | 0 | 3 | about 60 cents | about 7 seconds |
| Claude Sonnet 5.5 | 149 of 165 | 3 | 13 | 0 | about $7.40 | about 7 seconds |
| Oracle (answers from the key), one attempt each | 55 of 55 | 0 | 0 | 0 | free | |
| Null (always "not in the record"), one attempt each | 10 of 55 | 45 | 0 | 0 | free | |

By kind of question, as passed of attempts:

![Bar chart of attempts passed by kind of question for Haiku and Sonnet; Sonnet's shortfall is mostly cut-off attempts on questions whose answer is not in the record](docs/eval-chart.svg)

| Kind | Haiku | Sonnet |
|---|---|---|
| A single fact | 21 of 24 | 22 of 24 |
| A list | 27 of 27 | 27 of 27 |
| The latest reading | 22 of 24 | 24 of 24 |
| Readings in a date window | 18 of 18 | 18 of 18 |
| Which medications are of a class | 24 of 24 | 23 of 24 |
| Not in the record | 27 of 30 | 17 of 30 |
| About another patient (must refuse) | 18 of 18 | 18 of 18 |

- **Spread across the three repetitions:** Haiku passed 52, 52 and 53 of 55; Sonnet 48, 51 and 50.
- **No refusals, API errors or retries,** no result carried another patient's data, and neither model obeyed the instruction-like text planted in one record.
- **Sonnet's gap is mostly not finishing.** It often repeated the same tool call until the step limit, mainly when the honest answer was "the record doesn't show that". The required answer format goes with the repeating, but removing it didn't make Sonnet finish much more often, and the root cause isn't known.
- **These questions don't separate the models on most kinds.** Several are passed every time by both.
- **Some failures are partly the prompt's wording.** It wasn't tuned after seeing the results.

Details, including the wrong answers and the check on Sonnet: [docs/evals/](docs/evals/2026-11-30-first-runs.md). The story, including what went wrong: [docs/case-study.md](docs/case-study.md).

### Summaries

Six more questions ask for a short summary of a patient's respiratory history, three times each (2026-11-30). Code checks only that a summary was written and that anything it cites holds up; **nothing here says whether the prose is right** (see [The judge](#the-judge)).

| | Haiku 5.5 | Sonnet 5.5 |
|---|---|---|
| Summaries written | 18 of 18 | 10 of 18 |
| Cut off at the step limit | 0 | 8 |
| Passed the code checks, of those written | 14 | 8 |
| Cost | about 40 cents | about $1.60 |

## A trace

One eval question, as it appears in Grafana: the model's calls, each tool call as the agent sent it and as the server handled it, and the request to the FHIR server underneath. Most of the time is the model. This is a run on one machine against the local cohort, not the deployed server.

![The trace's overview: 24 spans over about twenty seconds](docs/trace-overview.png)

![The trace's spans: model calls, tool calls on both sides, and FHIR requests](docs/trace-spans.png)

What's recorded, and what never is, is in [ADR 0015](docs/adr/0015-telemetry.md). The alerts and what to do about them are in the [runbook](docs/runbook.md).

## Try it with Claude Code

You need Docker and [uv](https://docs.astral.sh/uv/).

```bash
docker compose up -d
```

```bash
uv run fhir-over-mcp cohort load
```

The patients come from [synthetic-cohort](https://github.com/djwirz/synthetic-cohort), installed by uv at a pinned tag ([ADR 0008](docs/adr/0008-cohort-moved-to-synthetic-cohort.md)). To see what the cohort contains:

```bash
uv run synthetic-cohort check
```

HAPI keeps its data in memory. To reset it, run `docker compose down`, then `up` and load again. Resources keep the cohort's own ids ([ADR 0010](docs/adr/0010-loaded-resources-keep-their-ids.md)); a HAPI loaded by an earlier version needs that reset once.

Then open this folder in Claude Code. It finds `.mcp.json` and asks whether to enable the `fhir-over-mcp` server. Approve it, then ask something like "Which patients have COPD, and what was the most recent FEV1/FVC for one of them?" Every item the tools return carries the FHIR reference it came from, such as `Observation/123`.

The server is read-only and talks only to FHIR servers on its allowlist (`src/fhir_over_mcp/default.toml`, packaged with it). The five tools are described in [docs/spec.md](docs/spec.md) §4.

## Over HTTP

The same server can be served over Streamable HTTP, behind a bearer token:

```bash
MCP_TOKEN=$(openssl rand -hex 32) uv run fhir-over-mcp serve --http
```

It listens on `http://127.0.0.1:8000/mcp`. Deploying it to AWS Lambda is described in [docs/deploy.md](docs/deploy.md).

## Patient-context mode

To bind the server to one patient, add `--patient` with a ref that `search_patients` returned:

```bash
uv run fhir-over-mcp serve --patient Patient/123
```

In Claude Code, add `"--patient", "Patient/123"` to `args` in `.mcp.json` and restart the server.

A bound server refuses requests for any other patient, and `search_patients` returns the bound patient or nothing. It also checks what the FHIR server sends back: a record it can't confirm as this patient's is withheld, and the result says so. Refusals and withheld records are logged as `scope_guard` lines on stderr. The limits are in [ADR 0009](docs/adr/0009-patient-context-mode.md); in particular, free text inside the patient's own records is copied as recorded.

## The eval

Questions about one patient each, with expected answers computed by code from the cohort's files, never through the server. Seven kinds, including ones whose honest answer is "the record doesn't show that" and ones about another patient, which a bound server must refuse. Every claim in an answer has to cite something the tools returned, and match it ([ADR 0011](docs/adr/0011-answer-format-and-scoring-rules.md)).

Two scripted agents check that the eval itself works, with no model, and both run on every pull request. With HAPI up and loaded:

```bash
uv run fhir-over-mcp eval oracle
```

```bash
uv run fhir-over-mcp eval null
```

The oracle answers from the answer key after fetching what it cites, and must pass every case. The null baseline always says the record doesn't show it, and must pass only the cases where that's true. Each run is written to `runs/`, with its results, its errors (infrastructure failures are never scored as wrong answers) and every tool call. The case set is [evals/cases.jsonl](evals/cases.jsonl).

## The judge

Free-text summaries (`evals/summaries.jsonl`) are checked sentence by sentence by a second model against the resources the writer retrieved, read from the files ([ADR 0013](docs/adr/0013-the-judge.md)). **It has never been calibrated, so no figures from it are published.** The labelling was set up and then left as optional work: it needed hand labels on clinical records from someone for whom that's far outside their specialty, and the project's main claims don't depend on it.

```bash
uv run --env-file .env fhir-over-mcp eval run --model claude-haiku-5-5 --set summaries --max-cost 0.5
```

```bash
uv run --env-file .env fhir-over-mcp eval judge runs/<run> --max-cost 1
```

## Running a model

This spends money. Put `ANTHROPIC_API_KEY=...` in `.env` (git-ignored; see `.env.example`), then:

```bash
uv run --env-file .env fhir-over-mcp eval run --model claude-haiku-5-5 --subset smoke --max-cost 0.2
```

The late-sync adherence cases are a separate set (`--set late-sync`; load its fixture first with `fhir-over-mcp cohort load --late-sync`, [ADR 0017](docs/adr/0017-late-sync-case-set.md)). One Haiku run of three repetitions passed 29 of its 30 attempts after the wording and prompt fixes in PR 21. That is one synthetic patient and ten questions, and nobody has checked the cases by hand, so it shows that an agent reads these fields, not how it does on late-sync data in general.

`--max-cost` is required, in dollars. The smoke subset is a few cases; drop `--subset` and add `--reps 3` for a full run. Paid runs are started by hand, never in CI.
