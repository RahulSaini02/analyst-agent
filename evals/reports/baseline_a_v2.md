# Report: baseline_a_v2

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
| tuning | 367 | 54.0% (48.8% to 59.0%) | 1 | 1.1 / 1.1 / 1.9 | 567,639 / 39,160 | $1.53 ($0.0042 per question) |
| held-out | 130 | 62.3% (53.7% to 70.2%) | 1 | 1.1 / 1.0 / 1.8 | 173,519 / 13,594 | $0.48 ($0.0037 per question) |
| all | 497 | 56.1% (51.7% to 60.4%) | 2 | 1.1 / 1.0 / 1.9 | 741,158 / 52,754 | $2.01 ($0.0040 per question) |

## Tuning: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|
| simple | 105 | 62.9% (53.3% to 71.5%) |
| moderate | 182 | 51.6% (44.4% to 58.8%) |
| challenging | 80 | 47.5% (36.9% to 58.3%) |

## Tuning: by database

| database | n | accuracy (95% CI) |
|---|---|---|
| card_games | 51 | 56.9% (43.3% to 69.5%) |
| debit_card_specializing | 30 | 50.0% (33.2% to 66.8%) |
| european_football_2 | 50 | 56.0% (42.3% to 68.8%) |
| financial | 32 | 59.4% (42.3% to 74.5%) |
| formula_1 | 66 | 43.9% (32.6% to 55.9%) |
| student_club | 48 | 70.8% (56.8% to 81.8%) |
| thrombosis_prediction | 50 | 40.0% (27.6% to 53.8%) |
| toxicology | 40 | 60.0% (44.6% to 73.7%) |

## Held-out: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|
| simple | 43 | 83.7% (70.0% to 91.9%) |
| moderate | 65 | 60.0% (47.9% to 71.0%) |
| challenging | 22 | 27.3% (13.2% to 48.2%) |

Held-out failures are not listed. They stay unread until the final run (T19).
