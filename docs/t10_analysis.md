# T10 analysis: why C underperforms B, and is the layer worth its tokens

Date: 2026-12-22. Data: the 367 tuning questions scored in all four runs (A, B, C, C2).
Held-out databases are not used. Numbers come from `evals/reports/t10_abc_comparison.md`.
The groupings below (evidence type, prose leaks, styles) are my own script heuristics, not a
human label pass. Each condition ran once, so some of the gaps are sampling noise.

## Results

| condition | accuracy | input tokens | cost |
|---|---|---|---|
| A schema only | 54.0% | 568k | $1.53 |
| B A + hint | 62.4% | 591k | $1.56 |
| C A + layer | 54.8% | 2,692k | $5.77 |
| C2 C + hint | 60.2% | 2,715k | $5.80 |

C2 vs B (layer given the hint): -2.2 points (-5.1 to +0.7), McNemar p = 0.20. The layer helped
on 11 questions and hurt on 19.

## Why C loses to B (facts)

1. **The hint carries the question-specific meaning, and the layer cannot.** Adding the hint back
   (C2) fixes 34 of the 44 questions B got right and C got wrong. C2 vs C is +5.4 points
   (p = 0.009).
2. **The gap is biggest where the hint holds a formula.** Where the BIRD evidence is a formula
   such as `percentage = DIVIDE(SUM(...), COUNT(...))`: A 52%, B 62%, C 48%, C2 59%. For
   value or definition style evidence: A 51%, B 59%, C 54%, C2 58%. A column-level layer
   describes columns, so it cannot hold a per-question calculation.
3. **Without the hint, C guesses.** Examples from the 44: it used `power = '?'` for the
   unknown power, it searched `molecule_id` for a bond id, and it added an `OWNER` filter nobody
   asked for. In 14 of the 44, C returned fewer columns than the gold query.
4. **A format leak costs about 1.4 points.** In C, 5 outputs had prose after the SQL, all 5 were
   SQL syntax errors, and none matched. C2 had 1, B and A had 0. The prompt forbids prose, so
   the model leaks when it is unsure.
5. **A ceiling.** 119 of 367 questions (32%) are wrong in B, C and C2 alike. That matches the T6
   finding that about a third of failures are suspect gold queries, so no prompt change reaches
   them.

My style check did not support the idea that the layer makes the model add more DISTINCT or
more columns: the DISTINCT rate is 19.1% for C and 19.6% for A. Not the cause.

## Are the tokens worth it

No, not in this form.

- The layer is 79% of C's input. It adds 2,000 to 11,000 tokens per question depending on the
  database.
- C vs A: +4.24 dollars for +3 correct answers (not significant), about $1.42 per extra correct.
- C2 vs B: +4.24 dollars for 8 fewer correct answers.
- The hint: B vs A is +31 correct answers for +$0.03, about $0.001 each. The hint is about 1,400
  times cheaper per correct answer than the layer.
- Layer size does not predict benefit. european_football_2 gets +11,300 tokens per question and
  moves +2.0 (C vs A) and -2.0 (C2 vs B). card_games gets +8,200 and moves -5.9. student_club is
  the one win (+6.2 for C vs A, +4,100 tokens), but C2 vs B is 0.0 there.

## What this does and does not show

- It shows that, as one full-layer block in a single call, the layer does not raise accuracy.
- It does not show the layer is useless. A single call does not use the confidence levels,
  clarifying questions or abstention the layer was built for. Those belong to D and E.
- Leakage: the `loan.status` and `examination.thrombosis` drafts used outside knowledge. This
  would flatter C, so the real effect is no larger than measured.
- One run per condition. A repeat run would tell how much of a 2 to 3 point gap is noise.

## Options (the owner decides; none is built)

1. **Retrieve instead of dump.** Send only the tables the question needs. That cuts layer tokens
   by roughly 70 to 80%. Retrieval is in the plan after T10, so this fits.
2. **Trim the layer.** Keep value maps and notes, which are the parts that carry real facts. Drop
   descriptions that repeat the column name. Cheap to test as C3.
3. **Keep the layer for D.** Use it for planner routing and clarification rather than for plain
   SQL generation.
4. **Raise the T11 bar.** The plan says T11 passes if it "matches or beats C". C is 54.8%, below
   B and C2. That deviates from the plan, so I'd compare against both C and B.
