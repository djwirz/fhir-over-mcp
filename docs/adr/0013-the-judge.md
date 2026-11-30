# 13. The judge for free-text answers

Date: 2026-11-30
Status: Accepted

## Context
[ADR 0005](0005-eval-design.md) allows a judge only where an answer is meant to be prose, and only once it's calibrated against hand labels. [ADR 0011](0011-answer-format-and-scoring-rules.md) leaves an answer's `text` unscored, so something stated only in prose goes unchecked. What the judge sees, which model it is and how far it has to agree with a person were open. They're settled here before any verdict exists, so the bar can't be fitted to the results.

## Options considered
What the judge checks the prose against:
1. **The tool results** the agent saw. Simple, but a tool that returned a wrong value would vouch for it.
2. **The retrieved resources, read from the bundle files,** as the citation check does.
3. **The patient's whole record.** Would credit a statement the agent never retrieved anything for.

Where the free-text cases go:
1. **In `cases.jsonl`.** One set, but its version changes, and the first runs stop being comparable.
2. **A separate file.**

The calibration sample:
1. **Sentences as the models wrote them.** Honest, but if nearly all are right it can't show the judge catches anything.
2. **Those plus errors planted by code.**

## Decision
- **Cases:** six summary cases, three asthma and three COPD patients, in `evals/summaries.jsonl`, run with `--set summaries`. Code checks only status `answered`, some text, and the citation check. The scorer version stays 1: a type is added and no existing rule changes.
- **Judge:** `claude-opus-5-5`, which isn't a model being judged. One request per summary; effort medium; no tools.
- **What it's told:** the question, the tool calls with how many items each returned, the retrieved resources read from the bundle files (option 2), and the sentences, split by code. No expected answer and no labels.
- **Verdicts:** `supported`, `unsupported` or `not_factual` per sentence. The figure reported is the share of factual sentences that are supported.
- **Calibration:** about forty sentences from the summaries, about twelve with a date, value, status or drug altered by code, shuffled. A person labels all of them without being told which were altered, and the judge is run on them only after every label is in (the command refuses earlier). The person's label is the truth, altered or not.
- **Not calibrated in v1.** The labelling is optional later work, and until it's done no figure from the judge is published. What follows is the bar for whoever takes it up.
- **Bar:** the judge gives the same label as the person on at least nine in ten, and flags at least eight in ten of the sentences the person calls unsupported. Below that, its figures are published as untrusted or not at all, and the judge's prompt isn't changed without saying so.

## Why
Calibration was set up and then not done. The labels would have come from the project's owner, who knows clinical records far less than their own specialty and didn't judge the time well spent for what it adds here. The project's main claims (read-only and scoped access, answers checked against the record by code, two models compared) don't rest on the judge. A model labelling in a person's place was ruled out: it would look like a human check without being one.

Bundle files keep the judge independent of the server, as the other checks are, while holding the writer to what it actually retrieved. A separate file protects the results already published. Planted errors are the only way to measure catching on a sample that may hold few natural mistakes.

## Consequences
- Nothing in v1 checks the prose of an answer. The summary cases report only what code measures.
- To calibrate later: `eval calibrate sample <summary runs>`, label every sentence (`eval calibrate show`), record them in `evals/judge-labels.jsonl`, then `eval calibrate judge`, which spends money.
- Faithfulness only. What a summary leaves out isn't measured.
- Forty sentences from one person is a small sample. The agreement figure is a rough check, not a precise one.
- Planted errors are easier or harder than natural ones in ways this doesn't measure.
- Changing the judge's prompt or model needs a new calibration.
- The judge and the summary writers come from the same model family, which could share blind spots.
