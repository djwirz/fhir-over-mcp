# First model runs, 2026-11-30

Claude Sonnet 5.5 and Haiku 5.5, 55 cases, three repetitions, settings from [ADR 0012](../adr/0012-agent-run-settings.md). The summaries beside this file are the runner's own output; the oracle and null runs used the same case set the day before. Trajectories are kept locally and aren't committed.

`pass_rate` in a summary is over scored attempts. Cut-off attempts are their own outcome (spec §5), so they're not in it: read it together with `truncated`. For Sonnet this matters, and the README shows passed, wrong and cut off separately.

## Wrong answers

| What happened | Haiku | Sonnet |
|---|---|---|
| Onset-date question: the condition's name given as the value, with the date in `date` | 2 | 2 |
| An extra claim, or an extra ref, pointing at the Patient resource, which doesn't hold it | 3 | 0 |
| "None of these medications count", reported as `answered` instead of `not_in_record` | 3 | 0 |
| An empty answer after a single search | 0 | 1 |

The first row is partly this project's wording: the prompt says what `value` is for a coded item and for a date, but not which applies when a question asks for a coded item's date. Nothing was changed after seeing these results, neither the prompt nor the scorer nor the limits.

## Sonnet's cut-off attempts

Sonnet hit the ten-request limit in 13 attempts, 12 of them on questions whose answer is "the record doesn't show that". In most, it repeated a tool call it had already made, got the same result, and did it again. Haiku didn't.

To see whether the required answer format caused this, four of the cheaper affected cases were run five times each with it and five times without it, alternating. Without it the final answer is prose, which can't be scored, so only the way each attempt ended is compared.

| Of 20 attempts | With the format (as run) | Without it |
|---|---|---|
| Repeated an identical call | 14 | 1 |
| Cut off at the step limit | 6 | 1 |
| Ended on an empty turn: stop reason `tool_use`, no content | 0 | 4 |
| Ended with an answer | 14 | 15 |

- The format goes with the **repeating**.
- It doesn't explain the **failure to finish**: without it, about as many attempts still ended with no answer, in a different shape.
- The request histories logged in this check were well formed: every tool call matched by its result, none empty. No fault was found in the agent's loop.
- **The root cause isn't known.** The sample is small, and tool descriptions, effort and thinking weren't varied.

So the Sonnet row measures this agent with this model and these settings, not the model by itself. The check was a throwaway script, not part of the repo.
