# Case study: FHIR over MCP

## The problem and the claim
An LLM asked about a patient's record can invent a reading, quote an old one, say "none" when a lookup failed, or pull in someone else's data. The claim here is narrow: an agent can be given a view of a record that is read-only, limited to one patient when asked to be, and cites where everything came from, and how often it still gets things wrong can be measured rather than asserted.

## The design in brief
- **An MCP server with five tools** over a FHIR server's synthetic records. It only sends GET, only to servers on an allowlist, and every item carries the reference of the resource it came from. "Nothing matched" and "couldn't get the data" are different results.
- **Patient-context mode.** Bound to one patient, it refuses others before asking the FHIR server, and withholds anything the server sends back that it can't confirm is theirs.
- **An eval with its answer key computed by code** from the cohort's files, never through the server and never by a model. Every claim in an answer must cite something the tools returned and match it. Two scripted agents, one that knows the answers and one that always says "not recorded", check the eval itself on every change.
- **A small deployment:** the same server over HTTP behind a token, on AWS Lambda, deployed from `main`, with traces, metrics and alerts in Grafana.

## The evidence
- **Two models, 55 questions, three attempts each** ([results](../README.md#results)). Haiku passed about nineteen attempts in twenty, Sonnet about nine in ten. Neither returned another patient's data, and neither obeyed an instruction planted in a record.
- **The gap between them was mostly not finishing.** Sonnet often repeated the same tool call until it hit the step limit, mainly when the honest answer was "the record doesn't show that". Requiring a structured answer goes with the repeating, but removing it didn't make Sonnet finish much more often. The cause isn't known.
- **The eval separates them less than hoped.** Several kinds of question were passed every time by both.
- **Traced end to end** ([the picture](trace-spans.png)): one question, from the model's calls through each tool call to the FHIR request underneath.
- **Alerts fired on purpose** ([runbook](runbook.md)), in drills against a made-up misbehaving FHIR server.

## What passing doesn't mean
Only the structured claims are checked, not the prose beside them. One answer that passed said a patient's 88 observations held "only FEV1/FVC ratio results". Only five of them are; the rest are heights, weights, blood pressures and so on. The claim the question needed, that no FEV1 volume is recorded, was right. A judge for prose was built to catch this kind of thing, but it was never compared with a person's labels, so it isn't trusted and nothing from it is published.

## How it was built
Built with Claude Code, in thin slices, each planned first and merged as a pull request. Decisions that would be expensive to reverse are in [ADRs](adr/).

## What went wrong
- **Reproducibility was claimed before it was checked.** The patient cohort turned out to differ between runs, for two separate reasons.
- **A check was narrower than its description:** a test said to cover both the server and the FHIR client covered only one.
- **Four questions gave away their answer.** They asked which drugs were of a class and named one of them. A person checking a sample by hand found it.
- **The prompt left a field ambiguous,** and both models failed the same question on it. It was left as it was, since tuning was kept out of scope.
- **A step was planned without saying it could be cut.** The judge and its calibration tooling were built before it was clear the hand-labelling wasn't worth doing.
- **The first deploy failed:** the permissions were written without asking GitHub what identity it actually presents.
- **The first late-sync questions were ambiguous.** Three of the ten failed for reasons of wording or an unstated rule, not because the agent misread the record. A paid run showed it. The questions and one line of the agent's prompt were fixed, and the rerun passed nearly all.
- **A library sent more telemetry than intended,** including account ids, until the first real trace was read.
- **Setting up tokens was clumsy.** The scripts asked for things that were already known, after a token that can only be copied once, and reported a refused token as a wrong name.

## What isn't proven
- The judge isn't calibrated.
- The late-sync cases are one synthetic patient and haven't been checked by hand.
- One main-set question, for a patient with no inhaled corticosteroid, fails every time because the agent says `answered` with nothing listed where the key says `not_in_record`. The agent's answer is arguably right. It was left as it was, since tuning is out of scope.
- The budget alarm exists but has never fired.
- No alert has fired from the deployed server; its short-lived copies may count differently from the drills.
- The deployed server reads a public sandbox, and the eval's results say nothing about it.
- It runs on an AWS free plan that ends in May 2027.

## What's next
This is the data and eval layer for Respiratory view. Tuning the agent, including Sonnet's stall, and calibrating the judge are left for later.
