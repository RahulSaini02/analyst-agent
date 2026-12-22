# T10: conditions A, B, C, C2, C3 side by side (haiku55)

- Questions: 367 tuning questions scored in every run (dropped per run: {'A': 0, 'B': 0, 'C': 0, 'C2': 0, 'C3': 0}).
- A = schema only.
- B = A plus the BIRD evidence hint.
- C = A plus the whole reviewed semantic layer, no hint.
- C2 = C plus the evidence hint (an ablation, not a deployable condition).
- C3 = C with only the tables the question needs, in lean form, no hint.
- Model: claude-haiku-5-5. Prompt versions: A: baseline_a_v2+cache; B: baseline_a_v2+cache; C2: baseline_c_v1+cache; C3: baseline_c_v1+cache; C: baseline_c_v1+cache.
- Accuracy is execution accuracy with a 95% Wilson interval. Paired intervals and McNemar p use the questions where the two runs disagree.
- Leakage caveat: the drafts for loan.status and examination.thrombosis used outside knowledge of the public dataset, so the layer conditions may be slightly flattered.
- Held-out databases are not in this report (no layer, and unread until T19).

## Accuracy

| condition | accuracy (95% CI) | SQL errors | tokens in / out | cached read | cost | per question |
|---|---|---|---|---|---|---|
| A | 41.1% (36.2% to 46.2%) | 1 | 567,272 / 154,165 | 97% | $0.08 | $0.0002 |
| B | 51.2% (46.1% to 56.3%) | 5 | 590,260 / 129,109 | 92% | $0.08 | $0.0002 |
| C | 42.5% (37.6% to 47.6%) | 0 | 2,715,195 / 176,141 | 99% | $0.12 | $0.0003 |
| C2 | 56.4% (51.3% to 61.4%) | 0 | 2,738,183 / 156,761 | 97% | $0.12 | $0.0003 |
| C3 | 41.1% (36.2% to 46.2%) | 0 | 1,793,787 / 176,140 | 32% | $0.22 | $0.0006 |

## Paired comparisons

| comparison | n | second minus first, points (95% CI) | only second right / only first right | McNemar p |
|---|---|---|---|---|
| B vs A (the hint) | 367 | +10.1 (+5.3 to +14.8) | 60 / 23 | <0.001 |
| C vs A (the whole layer) | 367 | +1.4 (-2.5 to +5.2) | 29 / 24 | 0.583 |
| C vs B (layer vs hint) | 367 | -8.7 (-13.6 to -3.8) | 28 / 60 | <0.001 |
| C2 vs C (the hint, given the layer) | 367 | +13.9 (+9.4 to +18.4) | 65 / 14 | <0.001 |
| C2 vs B (the layer, given the hint) | 367 | +5.2 (+1.6 to +8.8) | 33 / 14 | 0.008 |
| C3 vs C (retrieval and trimming) | 367 | -1.4 (-4.1 to +1.4) | 11 / 16 | 0.442 |
| C3 vs A (the lean layer) | 367 | +0.0 (-3.9 to +3.9) | 27 / 27 | 1.000 |

## By difficulty

| difficulty | n | A | B | C | C2 | C3 |
|---|---|---|---|---|---|---|
| simple | 105 | 47.6% (38.3% to 57.1%) | 63.8% (54.3% to 72.4%) | 49.5% (40.1% to 58.9%) | 65.7% (56.2% to 74.1%) | 49.5% (40.1% to 58.9%) |
| moderate | 182 | 39.0% (32.2% to 46.3%) | 48.9% (41.7% to 56.1%) | 43.4% (36.4% to 50.7%) | 54.9% (47.7% to 62.0%) | 40.7% (33.8% to 47.9%) |
| challenging | 80 | 37.5% (27.7% to 48.5%) | 40.0% (30.0% to 51.0%) | 31.2% (22.2% to 42.1%) | 47.5% (36.9% to 58.3%) | 31.2% (22.2% to 42.1%) |

## By database

| database | n | A | B | C | C2 | C3 |
|---|---|---|---|---|---|---|
| card_games | 51 | 37.3% (25.3% to 51.0%) | 47.1% (34.1% to 60.5%) | 43.1% (30.5% to 56.7%) | 52.9% (39.5% to 65.9%) | 45.1% (32.3% to 58.6%) |
| debit_card_specializing | 30 | 46.7% (30.2% to 63.9%) | 43.3% (27.4% to 60.8%) | 43.3% (27.4% to 60.8%) | 53.3% (36.1% to 69.8%) | 46.7% (30.2% to 63.9%) |
| european_football_2 | 50 | 48.0% (34.8% to 61.5%) | 70.0% (56.2% to 80.9%) | 54.0% (40.4% to 67.0%) | 70.0% (56.2% to 80.9%) | 48.0% (34.8% to 61.5%) |
| financial | 32 | 40.6% (25.5% to 57.7%) | 40.6% (25.5% to 57.7%) | 43.8% (28.2% to 60.7%) | 46.9% (30.9% to 63.6%) | 43.8% (28.2% to 60.7%) |
| formula_1 | 66 | 33.3% (23.2% to 45.3%) | 48.5% (36.8% to 60.3%) | 31.8% (21.8% to 43.8%) | 53.0% (41.2% to 64.6%) | 31.8% (21.8% to 43.8%) |
| student_club | 48 | 54.2% (40.3% to 67.4%) | 56.2% (42.3% to 69.3%) | 60.4% (46.3% to 73.0%) | 66.7% (52.5% to 78.3%) | 58.3% (44.3% to 71.2%) |
| thrombosis_prediction | 50 | 26.0% (15.9% to 39.6%) | 42.0% (29.4% to 55.8%) | 26.0% (15.9% to 39.6%) | 48.0% (34.8% to 61.5%) | 24.0% (14.3% to 37.4%) |
| toxicology | 40 | 50.0% (35.2% to 64.8%) | 57.5% (42.2% to 71.5%) | 42.5% (28.5% to 57.8%) | 57.5% (42.2% to 71.5%) | 37.5% (24.2% to 53.0%) |
