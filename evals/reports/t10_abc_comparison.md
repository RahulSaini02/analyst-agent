# T10.3: conditions A, B and C side by side

- Questions: 367 tuning questions scored in all three runs (dropped per run: {'A': 0, 'B': 0, 'C': 0, 'C2': 0}).
- A = schema only. B = A plus the BIRD evidence hint. C = A plus the reviewed semantic layer, no hint. C2 = C plus the evidence hint (a layer ablation, not a deployable condition).
- Runs: A = baseline_a_v2, B = baseline_b_v2, C = baseline_c_v1, C2 = baseline_c2_v1. Model claude-sonnet-5-5.
- A and B share one system prompt. C uses baseline_c_v1, so the A to C gap is the layer plus that prompt text.
- Accuracy is execution accuracy with a 95% Wilson interval. Paired intervals and McNemar p use only the discordant questions.
- Leakage caveat: the drafts for loan.status and examination.thrombosis used outside knowledge of the public dataset, so C may be slightly flattered on those entries.
- Held-out databases are not in this report (no layer, and unread until T19).

## Accuracy

| condition | accuracy (95% CI) | SQL errors | tokens in / out | cost | per question |
|---|---|---|---|---|---|
| A | 54.0% (48.8% to 59.0%) | 1 | 567,639 / 39,160 | $1.53 | $0.0042 |
| B | 62.4% (57.3% to 67.2%) | 2 | 590,627 / 38,258 | $1.56 | $0.0043 |
| C | 54.8% (49.7% to 59.8%) | 5 | 2,691,855 / 38,827 | $5.77 | $0.0157 |
| C2 | 60.2% (55.1% to 65.1%) | 1 | 2,714,843 / 37,222 | $5.80 | $0.0158 |

## Paired comparisons

| comparison | n | second minus first, points (95% CI) | only second right / only first right | McNemar p |
|---|---|---|---|---|
| B vs A (the hint) | 367 | +8.4 (+4.6 to +12.3) | 43 / 12 | <0.001 |
| C vs A (the layer) | 367 | +0.8 (-2.4 to +4.1) | 20 / 17 | 0.743 |
| C vs B (layer vs hint) | 367 | -7.6 (-11.7 to -3.6) | 16 / 44 | <0.001 |
| C2 vs C (the hint, given the layer) | 367 | +5.4 (+1.6 to +9.3) | 37 / 17 | 0.009 |
| C2 vs B (the layer, given the hint) | 367 | -2.2 (-5.1 to +0.7) | 11 / 19 | 0.200 |
| C2 vs A (hint and layer) | 367 | +6.3 (+2.1 to +10.4) | 42 / 19 | 0.004 |

## By difficulty

| difficulty | n | A | B | C | C2 |
|---|---|---|---|---|---|
| simple | 105 | 62.9% (53.3% to 71.5%) | 70.5% (61.2% to 78.4%) | 66.7% (57.2% to 75.0%) | 70.5% (61.2% to 78.4%) |
| moderate | 182 | 51.6% (44.4% to 58.8%) | 59.9% (52.6% to 66.7%) | 50.5% (43.3% to 57.7%) | 57.1% (49.9% to 64.1%) |
| challenging | 80 | 47.5% (36.9% to 58.3%) | 57.5% (46.6% to 67.7%) | 48.8% (38.1% to 59.5%) | 53.8% (42.9% to 64.3%) |

## By database

| database | n | A | B | C | C2 |
|---|---|---|---|---|---|
| card_games | 51 | 56.9% (43.3% to 69.5%) | 60.8% (47.1% to 73.0%) | 51.0% (37.7% to 64.1%) | 56.9% (43.3% to 69.5%) |
| debit_card_specializing | 30 | 50.0% (33.2% to 66.8%) | 56.7% (39.2% to 72.6%) | 53.3% (36.1% to 69.8%) | 56.7% (39.2% to 72.6%) |
| european_football_2 | 50 | 56.0% (42.3% to 68.8%) | 70.0% (56.2% to 80.9%) | 58.0% (44.2% to 70.6%) | 68.0% (54.2% to 79.2%) |
| financial | 32 | 59.4% (42.3% to 74.5%) | 62.5% (45.3% to 77.1%) | 56.2% (39.3% to 71.8%) | 56.2% (39.3% to 71.8%) |
| formula_1 | 66 | 43.9% (32.6% to 55.9%) | 54.5% (42.6% to 66.0%) | 47.0% (35.4% to 58.8%) | 54.5% (42.6% to 66.0%) |
| student_club | 48 | 70.8% (56.8% to 81.8%) | 79.2% (65.7% to 88.3%) | 77.1% (63.5% to 86.7%) | 79.2% (65.7% to 88.3%) |
| thrombosis_prediction | 50 | 40.0% (27.6% to 53.8%) | 52.0% (38.5% to 65.2%) | 38.0% (25.9% to 51.8%) | 50.0% (36.6% to 63.4%) |
| toxicology | 40 | 60.0% (44.6% to 73.7%) | 65.0% (49.5% to 77.9%) | 62.5% (47.0% to 75.8%) | 60.0% (44.6% to 73.7%) |
