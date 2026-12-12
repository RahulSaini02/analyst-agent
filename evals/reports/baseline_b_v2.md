# Report: baseline_b_v2

- Model: claude-sonnet-5-5
- Prompt version: baseline_a_v2
- Questions scored: 497 (excluded for unstable gold: 3)
- Accuracy is execution accuracy with a 95% Wilson interval.
- Latency is seconds per question: mean / p50 / p95 (model call plus SQL run).
- Tokens are input / output totals.
- Cost uses the prices given at report time: $2.0/M input, $10.0/M output.

## Summary

| split | n | accuracy (95% CI) | SQL errors | latency (s) | tokens | cost |
|---|---|---|---|---|---|---|
| tuning | 367 | 62.4% (57.3% to 67.2%) | 2 | 1.2 / 1.1 / 1.9 | 590,627 / 38,258 | $1.56 ($0.0043 per question) |
| held-out | 130 | 68.5% (60.0% to 75.8%) | 0 | 1.1 / 1.1 / 1.9 | 181,084 / 13,282 | $0.49 ($0.0038 per question) |
| all | 497 | 64.0% (59.7% to 68.1%) | 2 | 1.2 / 1.1 / 1.9 | 771,711 / 51,540 | $2.06 ($0.0041 per question) |

## Tuning: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|
| simple | 105 | 70.5% (61.2% to 78.4%) |
| moderate | 182 | 59.9% (52.6% to 66.7%) |
| challenging | 80 | 57.5% (46.6% to 67.7%) |

## Tuning: by database

| database | n | accuracy (95% CI) |
|---|---|---|
| card_games | 51 | 60.8% (47.1% to 73.0%) |
| debit_card_specializing | 30 | 56.7% (39.2% to 72.6%) |
| european_football_2 | 50 | 70.0% (56.2% to 80.9%) |
| financial | 32 | 62.5% (45.3% to 77.1%) |
| formula_1 | 66 | 54.5% (42.6% to 66.0%) |
| student_club | 48 | 79.2% (65.7% to 88.3%) |
| thrombosis_prediction | 50 | 52.0% (38.5% to 65.2%) |
| toxicology | 40 | 65.0% (49.5% to 77.9%) |

## Held-out: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|
| simple | 43 | 81.4% (67.4% to 90.3%) |
| moderate | 65 | 64.6% (52.5% to 75.1%) |
| challenging | 22 | 54.5% (34.7% to 73.1%) |

Held-out failures are not listed. They stay unread until the final run (T19).
