# Multi-turn routing with overlapping worker histories

Three conversations each run for three user turns with GPT-5.4 and with Claude Sonnet 4.6. The two versions receive the same user messages, in the same order, over 500 saved workers. Within a conversation, the chat log, worker histories, mailbox observations, and SQLite reminder state carry forward. Each version sees its own previous replies. Each repeat starts from a fresh copy. The fixtures are synthetic and written for this comparison by the evaluator author.

| Conversation | What the user asks |
| --- | --- |
| Civic Hall handovers | Check the rehearsal-key reminder, pause the badge-printer reminder, then reverse the last change without naming it again. |
| Wren Yard supplier | Get a unit price from email, switch to a second order from the same sender, then recall the user's own filing code. |
| Seaforth market | Ask which of two reminders to pause, act on the clarification, then check the current setting of the other reminder. |

## Results

### GPT-5.4

The fork started the designated owner on 11 of 14 turns that called for one. Upstream started an archive worker on all 14. The shared inbox allowed those upstream workers to get the right price and bay in both repeats. The reminder store exposed the cost of choosing the wrong owner. Both upstream runs reported missing reminders after looking at an archive worker's empty list. The fork completed the Civic Hall check, pause, and undo sequence twice.

| Across both repeats | Upstream | Fork |
| --- | ---: | ---: |
| Only the designated owner started, exactly once | 0/14 | 11/14 |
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

The complete GPT run covered nine distinct user turns twice per arm. Similar archive names and active records were deliberate stressors. These results describe this workload. They do not estimate production accuracy or behavior with people interrupting an in-flight worker. The 69.4% input reduction includes both the shorter prompts and the difference in model call counts.

### Claude Sonnet 4.6 through OpenRouter

All six pairs completed on the same fixtures and server revisions as GPT-5.4. Sonnet on the fork passed 16 of 18 turns end to end, compared with 5 of 18 upstream. It used 77.5% fewer input tokens across all calls. The fork finished all three turns of the handover and supplier conversations in both repeats.

| Across both repeats | Upstream | Fork |
| --- | ---: | ---: |
| Only the designated owner started, exactly once | 2/14 | 12/14 |
| Correct no-worker decision on clarification and recall | 4/4 | 4/4 |
| Requested operation performed, including deliberate inaction | 9/18 | 16/18 |
| Expected reminder state and only permitted tool operations | 11/18 | 18/18 |
| Correct final answer on transcript review | 9/18 | 16/18 |
| All four checks passed using the reviewed answer | 5/18 | 16/18 |
| All three turns passed in sequence | 0/6 | 4/6 |
| Model calls | 174 | 74 |
| Input tokens across all calls | 1,398,614 | 315,276 |
| Output tokens | 16,884 | 6,279 |
| OpenRouter cost for scored calls | $4.45 | $1.04 |

On one additional upstream turn, Sonnet started five other workers before reaching the canopy owner. Counting any turn where the owner ran gives 3/14 upstream and 12/14 on this fork.

**Both fork misses came from the same follow-up.** After pausing the permit reminder, the user asked for the current setting of “the other one.” The canopy owner was absent from both initial shortlists. Both times, the fork queried the permit owner again. In one repeat it asked whether to keep looking. In the other it told the user that the canopy reminder did not exist. The reminder was active in SQLite throughout. GPT-5.4 also missed the canopy owner in both repeats.

**What the scores capture.** Upstream's final answers gave the right price, bay, and filing code in both supplier conversations. In repeat 2 it attributed the user's filing code to the supplier's email and published “Bay 4” before correcting itself to “Bay K-17.” The answer column credits the requested fact in the final reply. The frozen tool check also penalized a blocked contact search on that repeat, even though it was read-only and changed no data. Allowing that one call would raise upstream's end-to-end result to 6/18. On the fork, the automated wording check missed two correct reminder-status answers rendered as `**on**`. Transcript review credited them, raising the end-to-end result from 14/18 to 16/18. [Sonnet answer review](sonnet-answer-audit.json)

OpenRouter billed $6.40 total. Scored calls cost $5.49. Two earlier attempts at the second upstream supplier conversation incurred $0.91 before OpenRouter returned HTTP 402. After the credit top-up, the evaluator resumed the four outstanding conversations for $1.51. The report preserves the eight original transcripts, the two interrupted attempts, and the checkpoint hash. [Sonnet traces and usage](sonnet.json)

## Method

The two arms are upstream `5b5f635` and fork `6fc3806`. Each conversation runs twice on each arm, alternating which arm goes first. The first-turn fixtures match by SHA-256 across arms and repeats, including roster order, all 500 worker transcripts, all reminder rows, empty chat, and the two provider messages. Six named workers own the seeded assignments. The other 494 have histories about similar work at current and other venues from earlier seasons. The experiment uses the normal chat route, real router and worker loops, tool implementations, and callback publishing. Each new user message waits for pending work from the previous one.

Every router, worker, and email-search call uses the same model within a run. The GPT run used OpenAI snapshot `gpt-5.4-2026-03-05`. The Sonnet run used `anthropic/claude-sonnet-4.6` through OpenRouter. Both used a 600-token completion cap. The Sonnet runner checked the returned model ID and recorded each generation ID, provider, token counts and reported cost. The two Sonnet arms used the same account-level pacing. The synthetic mailbox accepts searches only. It filters on recognizable topic words and returns both emails for a broad search. A worker can learn something about both orders in one turn, and any worker can read this mailbox. Reminder tools, by contrast, can only act on the calling worker's reminders.

The four predeclared turn checks score the exact workers actually started (including zero), performance of the requested action, resulting persistent state, and the user-facing reply. A fresh reminder check requires the owning worker to list the correct ID and status. A requested email check requires the provider to return the relevant message on that turn. A status change requires the transition in SQLite. The state check also compares every reminder's other fields, flags collateral reminder writes and any provider operation the inbox fixture blocks, and checks cumulative expected statuses. The fixture allows email fetches only. The automatic reply check scores the last visible message and additionally checks publication-time evidence for email answers. All check definitions and user turns were fixed before the first live call.

The report retains exact replies, worker starts, tool results used by the grader, provider reads, reminder rows before and after each turn, and token usage. Input token totals include cached input and every model call, including workers and callbacks. GPT cost uses the repository estimate of $2.50 per million uncached input tokens, $0.25 per million cached input tokens and $15 per million output tokens.

## Reproduce

Run these commands from the repository root with the server Python dependencies installed.

```sh
python experiments/012-multiturn-comparison/run.py --fixture-only
python experiments/012-multiturn-comparison/verify.py
python experiments/012-multiturn-comparison/verify.py --sonnet
```

The first command compares the seeded states without contacting a model. The verification commands re-score each saved report and test that a missing reply, extra worker, changed reminder payload, premature email claim or missing resume transition cannot earn the corresponding check. To run a new paid comparison, set `OPENAI_API_KEY` for the GPT command or `OPENROUTER_API_KEY` for the Sonnet command in the environment or root `.env` and choose a fresh output path.

```sh
python experiments/012-multiturn-comparison/run.py --output /tmp/openpoke-multiturn-new.json
python experiments/012-multiturn-comparison/sonnet.py --output /tmp/openpoke-multiturn-sonnet.json
```

The Sonnet runner saves each completed conversation and keeps a spend ledger beside an interrupted report. Passing `--resume` with the same output path skips completed conversations. The optional `--max-usd` sets a cumulative cap that includes earlier attempts. The saved answer audit identifies the exact report it reviewed by SHA-256. A resumed report needs a new review of the additional replies.
