# Multi-turn routing with overlapping worker histories

Three new conversations each run for three user turns. The two versions receive the same user messages, in the same order, over 500 saved workers. Within a conversation, the chat log, worker histories, mailbox observations, and SQLite reminder state carry forward. Each version sees its own previous replies. Each repeat starts from a fresh copy. The fixtures are synthetic and written for this comparison by the evaluator author.

| Conversation | What the user asks |
| --- | --- |
| Civic Hall handovers | Check the rehearsal-key reminder, pause the badge-printer reminder, then reverse the last change without naming it again. |
| Wren Yard supplier | Get a unit price from email, switch to a second order from the same sender, then recall the user's own filing code. |
| Seaforth market | Ask which of two reminders to pause, act on the clarification, then check the current setting of the other reminder. |

## Results

The fork started the designated owner on 11 of 14 turns that called for one. Upstream started an archive worker on all 14. The shared inbox allowed those upstream workers to get the right price and bay in both repeats. The reminder store exposed the cost of choosing the wrong owner. Both upstream runs reported missing reminders after looking at an archive worker's empty list. The fork completed the Civic Hall check, pause, and undo sequence twice.

| Across both repeats | Upstream | Fork |
| --- | ---: | ---: |
| Correct owner started when required | 0/14 | 11/14 |
| Correct no-worker decision on clarification and recall | 4/4 | 4/4 |
| Requested operation performed, including deliberate inaction | 8/18 | 15/18 |
| Expected persistent state and no disallowed writes | 12/18 | 18/18 |
| Correct final answer on transcript review | 8/18 | 17/18 |
| All four checks passed using the reviewed answer | 4/18 | 15/18 |
| All three turns passed in sequence | 0/6 | 3/6 |
| Model calls | 111 | 85 |
| Input tokens across all calls, including cache hits | 848,859 | 260,006 |
| Output tokens | 4,910 | 4,509 |
| Estimated model cost | $1.09 | $0.37 |

**What still fails.** After successfully pausing the permit reminder, the fork missed the canopy owner on both follow-ups asking for the current setting of “the other one.” That owner was absent from the five names initially shown in both repeats. Once the fork answered from history and happened to be right. Once it checked the permit worker again and could not confirm the canopy's status. The third missed dispatch occurred on the switch between email orders. On that repeat the right owner was initially shown, but the fork already had the right bay from the previous broad search and answered without rereading. These are distinct failure modes.

**Answer review.** The frozen grader returned 3/18 fully passing turns upstream and 15/18 on the fork. Reading all 36 final replies revealed false positives on negations like “nothing got paused” and a false negative on a clarification written without a question mark. The table uses a separate post-run reading of answer meaning. The original worker, action and state checks are preserved. The raw report still contains every original score. [Answer judgments and notes](answer-audit.json) · [Raw traces and checks](openai.json)

Each arm saw nine distinct user turns replayed twice on one model. Similar archive names and active records were deliberate stressors. These results describe this workload. They do not estimate production accuracy or behavior with people interrupting an in-flight worker. The 69.4% input reduction includes both the shorter prompts and the difference in model call counts.

## Method

The two arms are upstream `5b5f635` and fork `6fc3806`. Each conversation runs twice on each arm, alternating which arm goes first. The first-turn fixtures match by SHA-256 across arms and repeats, including roster order, all 500 worker transcripts, all reminder rows, empty chat, and the two provider messages. Six named workers own the seeded assignments. The other 494 have histories about similar work at current and other venues from earlier seasons. The experiment uses the normal chat route, real router and worker loops, tool implementations, and callback publishing. Each new user message waits for pending work from the previous one.

Every model call uses OpenAI GPT-5.4 snapshot `gpt-5.4-2026-03-05`, with a 600-token completion cap. The synthetic mailbox accepts searches only. It filters on recognizable topic words and returns both emails for a broad search. A worker can learn something about both orders in one turn, and any worker can read this mailbox. Reminder tools, by contrast, can only act on the calling worker's reminders.

The four predeclared turn checks score the exact workers actually started (including zero), performance of the requested action, resulting persistent state, and the user-facing reply. A fresh reminder check requires the owning worker to list the correct ID and status. A requested email check requires the provider to return the relevant message on that turn. A status change requires the transition in SQLite. The state check also compares every reminder's other fields, flags collateral reminder writes and attempted mailbox writes, and checks cumulative expected statuses. The automatic reply check scores the last visible message and additionally checks publication-time evidence for email answers. All check definitions and user turns were fixed before the first live call.

The report retains exact replies, worker starts, tool results used by the grader, provider reads, reminder rows before and after each turn, and token usage. Input token totals include cached input and every model call, including workers and callbacks. Cost uses the repository estimate of $2.50 per million uncached input tokens, $0.25 per million cached input tokens and $15 per million output tokens.

## Reproduce

Run these commands from the repository root with the server Python dependencies installed.

```sh
python experiments/012-multiturn-comparison/run.py --fixture-only
python experiments/012-multiturn-comparison/verify.py
```

The first command compares the seeded states without contacting a model. The second verifies the saved report, re-scores it, and tests that a missing reply, extra worker, changed reminder payload, premature email claim or missing resume transition cannot earn the corresponding check. To run a new paid comparison, supply an OpenAI key in the environment or root `.env` and use a fresh output path.

```sh
python experiments/012-multiturn-comparison/run.py --output /tmp/openpoke-multiturn-new.json
```
