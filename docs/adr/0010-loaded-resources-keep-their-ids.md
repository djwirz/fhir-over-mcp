# 10. Loaded resources keep the ids they have in the bundle files

Date: 2026-11-29
Status: Accepted

## Context
Expected answers are computed from the cohort's bundle files ([ADR 0005](0005-eval-design.md)), and every answer cites the resources it rests on. The files name each resource with Synthea's id. The loader posted the bundles as they were, so HAPI gave every resource its own id ([ADR 0007](0007-cohort-composition.md), [ADR 0008](0008-cohort-moved-to-synthetic-cohort.md)), and a ref in an answer couldn't be looked up in the files. The eval needs that lookup to check a cited value, and to re-score a saved run.

## Options considered
1. **Load with the files' ids.** The loader asks for `PUT Type/<id>` where the bundle says `POST Type`. A ref then means the same resource in the files, on the server, after a reload and in a saved trajectory. It changes the loader, and needs a server that accepts client-assigned ids.
2. **Keep the server's ids and save a map at load time.** The bundles go in unchanged, but every run and every re-score depends on a side file that matches one particular load.
3. **Match tool results to the files by content.** No change to loading, but duplicates are ambiguous, and the matching would lean on the tool output that's being tested.

## Decision
Option 1. For each unconditional create in a transaction bundle (the patient bundles), the loader rewrites the request to `PUT Type/<id>`. The hospital and practitioner bundles are batches of conditional creates and go in unchanged; no tool reads them. This supersedes the note in ADRs 0007 and 0008 that HAPI assigns its own ids.

## Why
It's a few lines in the one write path the repo already has, and it makes the answer key, the server and saved runs speak about the same things without any state in between. HAPI accepts the ids and resolves the bundles' `urn:uuid` references to them, and loading twice leaves the same resources.

## Consequences
- A HAPI loaded before this change has other ids: restart it and load again. The eval checks for this before a run and says so.
- A server that refuses client-assigned ids couldn't be loaded this way. The loader only writes to a local server, so that's our own HAPI.
- Saved trajectories can be re-scored against the files with no server.
- Moving to a cohort with different ids changes the case set, as any new cohort tag does.
- The loader is still local-only, and neither the server nor the FHIR client can reach it.
