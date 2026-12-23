# T11 to T13: the agent loop, the critic, and asking

Date: 2026-12-22. Model for every node: Claude Haiku 5.5 (planner and writer at medium effort, critic
at high, adaptive thinking, cached schema and layer prefix). 367 tuning questions, held-out untouched.
One run per condition. Reports: `evals/reports/t13_curves__haiku55.md` and `.svg`,
`t13_threshold__haiku55.md`. Traces: `evals/traces/` (git-ignored).

## Results

| condition | accuracy | silent wrong | asked | cost |
|---|---|---|---|---|
| A schema only | 41.1% | 58.9% | 0 | $0.08 |
| B A plus hint | 51.2% | 48.8% | 0 | $0.08 |
| C A plus layer | 42.5% | 57.5% | 0 | $0.12 |
| C2 C plus hint | 56.4% | 43.6% | 0 | $0.12 |
| T11 loop, planner with advice | 36.5% | 62.4% | 0 | $0.45 |
| loop, no planner | 42.8% | 57.2% | 0 | $0.14 |
| loop, planner tables only | 42.8% | 55.9% | 0 | $0.46 |
| loop, planner v2 prompt | 42.0% | 55.9% | 0 | $0.43 |
| D loop plus critic (no planner) | 42.8% | 55.0% | 0 | $0.36 |
| D with planner tables | 42.8% | 54.5% | 0 | $0.69 |
| D given the hint on every question | 57.2% | 42.5% | all | $0.31 |
| **E: D that asks below confidence 0.80** | **51.5%** | **35.7%** | 170 (46%) | $0.58 |

Silent wrong = an answer returned with no uncertainty flag that is wrong, as a share of all questions.
Paired: E vs D +8.7 points (p < 0.001), E vs C +9.0 (p < 0.001), E vs B +0.3 (equal, with the hint on
only 46% of questions), D vs C +0.3 (no difference).

## What we learned

1. **The planner's advice hurt.** With the first planner prompt the loop scored 36.5%, 6 points below
   C (p = 0.0016). The same writer without a planner scored 42.8%. The planner over-read questions
   ("accounts opened" became a join through disp and account) and proposed optional extra columns,
   while the gold queries take the plain reading. Keeping only its table choice, or a tighter v2
   prompt, brings it back to C's level but adds nothing over the writer alone. D and E therefore run
   without the planner. The planner node, tools and tests stay in the code as an option.
2. **The critic does not raise accuracy.** Of 29 retried questions, 25 were wrong before and after,
   2 right before and after, 2 went from right to wrong, and none from wrong to right. Empty-result
   rules burned three retries on questions whose premise the data cannot meet (September 2013, a
   nationality column). The model critic's rejections mostly asked for a definition only the user has
   (a normal range, the code for "severe"), and the writer then guessed a new constant.
3. **Its confidence is useful for ranking, not as a probability.** AUC 0.71. Accuracy rises from about
   25% at confidence 0.6 to 69% at 0.9, but the model is overconfident: answers it rates 0.8 are right
   about 55% of the time. The top half by confidence is right 59% of the time.
4. **Asking is what works.** The doubts the critic raises are exactly the missing definitions. E asks
   about 46% of questions, and every one of the 174 clarifying questions read as specific and plain
   (one mentioned a table). With the hint as the answer E reaches B's accuracy and cuts silent-wrong
   answers from 55% to 36% of all questions.

## Decisions and deviations from the plan

- Planner left out of D and E (finding 1). The plan lists it as part of D.
- Threshold 0.80, chosen on the tuning data by the rule "highest accuracy asking at most 50% of
  questions" (`scripts/choose_threshold.py`, saved to `evals/config/thresholds.json`). The cap is a
  product choice. A first rule (95% of the gain) picked 0.95 and asked 99% of questions, so it was
  replaced. The threshold is one number fitted on the same questions it is reported on.
- Checkpointer: in-memory (as agreed). The ADR asks for Postgres before T16.
- `route: clarify` in the planner stays off. Asking is decided only by confidence.
- The oracle answers a clarifying question with the whole evidence hint. That is an upper bound: a
  real user answers only what was asked, and may not know.
- The clarification memory store (`analyst/memory/store.py`) is built and tested but not used in the
  evaluation, because stored answers would be other questions' hints.
- A minimal SELECT-only guard (`guardrails/sql_policy.py`) was pulled forward from T15.2.

## Caveats

- Haiku only, one run each: gaps of 2 to 3 points are inside the noise. Haiku scored 13 points below
  Sonnet on condition A, so the Sonnet run is still to do, as agreed.
- Critic overconfidence means 44% of E's unflagged answers are still wrong. Silent wrong falls but is
  far from zero.
- The layer still contains about 80 entries that outside documentation, not the data, supports.

## How to reproduce

    uv run python -m scripts.run_eval --condition agent_e --model claude-haiku-5-5 \
      --max-tokens 8000 --tuning-only --workers 8 --tag haiku55
    uv run python -m scripts.make_curves --tag haiku55 --price-in 0.10 --price-out 0.50 \
      --price-cache-write 0.125 --price-cache-read 0.01
    uv run python -m scripts.run_agent --question-id 100 --out-dir runs/demo [--replay]
