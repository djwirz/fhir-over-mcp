# Summary runs, 2026-11-30

Six summary cases ([ADR 0013](../adr/0013-the-judge.md)), Claude Sonnet 5.5 and Haiku 5.5, three repetitions, the same agent settings as the [first runs](2026-11-30-first-runs.md). The summaries beside this file are the runner's own output.

- **Haiku is in two files.** Its first run was stopped by its cost cap after one pass: one attempt's prompt went over the size where Haiku's price rises. The other two passes were run separately.
- **Passing here means little.** Code checks the status, that there's some text, and the cited claims. The prose isn't checked: the judge that would do it was never calibrated, so its output isn't reported.
- **Failures** were all unsupported claims: Haiku 5 (3 wrong values, 2 wrong dates), Sonnet 2 (dates).
- **Sonnet was cut off** at the ten-request limit in 8 of 18 attempts. Half repeated an identical call, as in the first runs; the others were still making new lookups when the limit came. Nothing was changed in response.
