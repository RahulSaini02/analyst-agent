# Report: baseline_a

- Model: claude-sonnet-5-5
- Prompt version: baseline_a_v1
- Questions scored: 497 (excluded for unstable gold: 3)
- Accuracy is execution accuracy with a 95% Wilson interval.
- Latency is seconds per question: mean / p50 / p95 (model call plus SQL run).
- Tokens are input / output totals.
- Cost uses the prices given at report time: $2.0/M input, $10.0/M output.

## Summary

| split | n | accuracy (95% CI) | SQL errors | latency (s) | tokens | cost |
|---|---|---|---|---|---|---|
| tuning | 367 | 39.8% (34.9% to 44.9%) | 0 | 1.6 / 1.3 / 3.0 | 751,139 / 56,122 | $2.06 ($0.0056 per question) |
| held-out | 130 | 46.9% (38.6% to 55.5%) | 1 | 1.5 / 1.3 / 2.5 | 238,519 / 19,709 | $0.67 ($0.0052 per question) |
| all | 497 | 41.6% (37.4% to 46.0%) | 1 | 1.5 / 1.3 / 2.9 | 989,658 / 75,831 | $2.74 ($0.0055 per question) |

## Tuning: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|
| simple | 105 | 43.8% (34.7% to 53.4%) |
| moderate | 182 | 39.6% (32.7% to 46.8%) |
| challenging | 80 | 35.0% (25.5% to 45.9%) |

## Tuning: by database

| database | n | accuracy (95% CI) |
|---|---|---|
| card_games | 51 | 39.2% (27.0% to 52.9%) |
| debit_card_specializing | 30 | 36.7% (21.9% to 54.5%) |
| european_football_2 | 50 | 36.0% (24.1% to 49.9%) |
| financial | 32 | 37.5% (22.9% to 54.7%) |
| formula_1 | 66 | 27.3% (18.0% to 39.0%) |
| student_club | 48 | 54.2% (40.3% to 67.4%) |
| thrombosis_prediction | 50 | 40.0% (27.6% to 53.8%) |
| toxicology | 40 | 52.5% (37.5% to 67.1%) |

## Held-out: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|
| simple | 43 | 60.5% (45.6% to 73.6%) |
| moderate | 65 | 47.7% (36.0% to 59.6%) |
| challenging | 22 | 18.2% (7.3% to 38.5%) |

Held-out failures are not listed. They stay unread until the final run (T19).
