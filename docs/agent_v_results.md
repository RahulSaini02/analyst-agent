# Vote agent results: self-consistency, Opus 5.5 and the deployed policy

Date: 2026-12-22. BIRD Mini-Dev, PostgreSQL, **tuning split only** (367 scored questions on 8
databases; 2 unstable gold queries excluded). The 3 held-out databases were not read or run.

## What was built

- **Writer prompt v2** (`src/analyst/prompts/sql_writer_v2.md`): generic answer-shape rules drawn
  from the tuning failures. The biggest single error class in Sonnet's B run was answer shape
  (about 35 of 138 misses): extra ID columns, sort keys, label columns, a yes/no label next to the
  number that was asked. v2 says to return exactly what is asked, to keep NULLs out of top/bottom
  sorts, to avoid integer division, and to follow a given formula literally.
- **Candidates and vote** (`src/analyst/agents/candidates.py`): 5 SQL candidates from one cached
  prompt, each checked by the SELECT-only guard and run; a failed candidate gets one repair call
  with its error. Candidates whose results are equal as sets form a group. The biggest group wins,
  and its share (1/5 to 5/5) is the confidence. No extra model call is needed for the confidence.
- **BIRD set comparison** (`compare_results_set`): BIRD's official rule (rows as sets) is now
  recorded on every new record as `set_match`, next to our stricter comparison (row order when the
  gold query is ordered, duplicate rows). Strict stays the headline.
- **Narrator** (`src/analyst/agents/narrator.py`): a plain-English answer. A check in code blocks
  any number that is not in the result, the question or the SQL; a second failure falls back to a
  template answer.
- **App**: chat UI, admin dashboard, usage log, API routes (see the README).

## Results (tuning split, n = 367)

"Unflagged" means answered with no uncertainty flag. Silent wrong = unflagged and wrong (strict),
as a share of all questions.

| run | strict (95% CI) | BIRD set | unflagged | strict on unflagged (95% CI) | set on unflagged (95% CI) | silent wrong | $/question | median s |
|---|---|---|---|---|---|---|---|---|
| B: schema + hint, Sonnet, one call | 62.4% (57.3 to 67.2) | n/a | 100% | 62.4% | n/a | 37.6% | $0.0043 | 1.1 |
| C: schema + layer, Sonnet, one call | 54.8% (49.7 to 59.8) | n/a | 100% | 54.8% | n/a | 45.2% | $0.0157 | 1.2 |
| V: vote, Sonnet | 58.6% (53.5 to 63.5) | 62.7% | 83.1% | 64.3% | 68.5% | 29.7% | $0.0211 | 4.9 |
| V + hint every question, Sonnet | 65.4% (60.4 to 70.1) | 70.0% | 88.0% | 69.0% | 74.3% | 27.2% | $0.0184 | 2.9 |
| F: vote, ask first, Sonnet | 63.5% (58.4 to 68.3) | 67.6% | 85.3% | 69.0% | 73.5% | 26.4% | $0.0297 | 5.3 |
| V: vote, Opus | 80.1% (75.7 to 83.9) | 83.7% | 96.2% | 80.5% | 84.1% | 18.8% | $0.0303 | 3.6 |
| V + hint every question, Opus | 79.6% (75.1 to 83.4) | 83.1% | 96.5% | 80.2% | 83.9% | 19.1% | $0.0271 | 2.7 |
| F: vote, ask first, Opus | 79.6% (75.1 to 83.4) | 83.4% | 97.3% | 79.8% | 83.8% | 19.6% | $0.0338 | 3.8 |
| **VU: vote, flag unless 5/5, Opus (deployed)** | **80.1% (75.7 to 83.9)** | **83.7%** | **90.7%** | **82.9% (78.5 to 86.5)** | **86.8% (82.7 to 90.0)** | **15.5%** | $0.0303 | 3.6 |

F rows are computed from V and V + hint with no new model calls (`scripts/simulate_f.py`): when V
is not unanimous, F takes the V + hint answer, which is exactly what the evaluation's oracle would
return. VU rows are V's own records with the flag moved to 1.0, which is exact.

Paired tests (McNemar, same questions):
- Opus V vs Sonnet V: +21.5 points (95% CI 17.3 to 25.8), p < 10^-22. Opus right and Sonnet wrong on
  80 questions; the reverse on 1.
- Sonnet V vs Sonnet C (v1 prompt, one call): +3.8 points, p = 0.04.
- Sonnet F vs Sonnet V: +4.9 points, p < 0.001 (asking helps Sonnet).
- Opus F vs Opus V: -0.5 points, p = 0.69 (asking adds nothing for Opus).
- Opus V (layer, no hint) vs Opus V + hint: +0.5 points, p = 0.85 (the layer replaces the hint).

## Findings

1. **Agreement is a strong confidence signal.** Sonnet: unanimous answers are 70% right, 4-of-5
   answers 44%, lower shares 10% to 42%. That separates right from wrong far better than the
   T12 LLM critic did (its AUC was 0.71), and it costs nothing extra.
2. **The model is the biggest lever.** Opus 5.5 lifts strict accuracy from 58.6% to 80.1% on the
   same prompts, at about 1.4 times Sonnet's cost per question.
3. **With Opus, the semantic layer replaces the hint.** V without the hint (80.1%) is as good as V
   with it (79.6%). This is the project's condition C versus B claim, on the tuning split.
4. **Asking first helps weaker models only.** E/F asking added 9 points for Haiku and 5 for Sonnet,
   and nothing for Opus. The deployed policy therefore never blocks: it answers, flags when the
   candidates disagree, and offers one clarifying question that the user may answer to refine.
5. **The 85% target.** Measured by BIRD's official set comparison, the deployed agent's unflagged
   answers are **86.8%** right (95% CI 82.7% to 90.0%) on 90.7% of questions; by our stricter
   comparison they are 82.9%. Over all questions, accuracy is 80.1% strict and 83.7% set. So the
   target is met only for unflagged answers under the official comparison, and the interval still
   reaches below 85%. Over all questions it is not met.

## Why not higher: the gold SQL

An audit of BIRD Mini-Dev (Jin et al., "Pervasive Annotation Errors Break Text-to-SQL Benchmarks
and Leaderboards", arXiv 2601.08778, PVLDB 19(5)) found at least one error in 52.8% of its
examples. Reading 14 of Sonnet's unanimous misses with the hint, about 10 were gold problems:
the gold ignores its own hint's formula (Q219, Q1239), sorts ascending for "highest" (Q1029),
groups wrongly (Q1322), or returns columns nobody asked for (Q1427).

To size this, `scripts/judge_run.py` had Opus 5.5 adjudicate the 60 set mismatches of the deployed
run (cost $0.68): 41 agent_correct, 6 both_acceptable, 13 agent_wrong. **Adjudicated accuracy is
96.5% overall and 97.6% on unflagged answers. This number is unverified**: the judge is the same
model family that wrote the SQL, so it may favour its own answers. A spot check of 12 of its
agent_correct calls agreed with 11 or 12, but that check was also done by an AI. The plan's rule
applies: a person must label `evals/reports/agent_vu__opus55.calibration.csv` (40 rows) and run
`--agreement` before the adjudicated score means anything. It is not comparable to leaderboards.

## What did not work (tried after the main runs, 2026-12-22)

- **Higher thinking effort.** Opus at effort high on a random 80-question sample: 82.5% set
  accuracy against 85.0% at medium on the same questions (0 gained, 2 lost), at about 20% more
  cost. Effort stays medium.
- **An LLM selector for split votes.** On the 32 questions where the 5 candidates disagreed, Opus
  was shown each distinct query and result and asked to pick. The majority vote was right on 16,
  the selector on 14; it changed only 2 picks and both got worse ($0.70). Some candidate held the
  gold result on 28 of the 32, but nothing in the question or results reliably marks which.
- **Asking first with Opus** (agent_f): no gain, see the table.
- **Writer prompt v3** (added rules: return all rows tied for a superlative, count DISTINCT
  entities through joins, skip NULLs of the asked value on the chosen row, "beyond" is strictly
  greater). On the 154 questions finished before the API usage limit stopped the run, set
  accuracy fell from 81.2% (v2) to 78.6% (4 gained, 8 lost, p = 0.39). v2 stays; v3 was removed.

**Ceiling with the current answers.** Picking the better of the no-hint and hinted Opus answers
for every question (an oracle no real policy can beat) gives 86.6% set accuracy. Fixing every
mismatch the judge blames on the agent gives 87.2%. The other 12.8% of questions are mismatches
the judge traces to gold errors or ambiguity. So >85% over all questions, measured against
BIRD's gold, needs the agent to be almost flawless on the questions it can win, and the gains
left are mostly definitions the question does not state (which only the user can supply).

## Caveats

- Tuning split only. The prompts, K, the threshold and the model were chosen on these questions,
  so these numbers are optimistic. The held-out run (T19) is the real test.
- Contamination: BIRD's dev questions and gold SQL have been public since 2023. A newer model may
  have seen them in training; nothing here rules that out.
- One run per condition; sampling makes vote results vary a little between runs.
- The oracle answers every clarifying question with the whole hint, which is generous.

## API usage limit

On 2026-12-23 at 00:25 UTC the API refused further calls: "You have reached your specified API
usage limits. You will regain access on 2027-01-01 at 00:00 UTC." No evals, and no questions in
the app, can run until then, unless the limit is raised in the Claude Console.

## Cost of this work

Sonnet runs $14.50, Opus runs $21.07, pilots about $4, judge $0.68, a few live app questions:
about **$40.5** in total.
