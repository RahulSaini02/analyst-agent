# Report: baseline_c_v1

- Model: claude-sonnet-5-5
- Prompt version: baseline_c_v1
- Questions scored: 367 (excluded for unstable gold: 3)
- Accuracy is execution accuracy with a 95% Wilson interval.
- Latency is seconds per question: mean / p50 / p95 (model call plus SQL run).
- Tokens are input / output totals.
- Cost uses the prices given at report time: $2.0/M input, $10.0/M output.

## Summary

| split | n | accuracy (95% CI) | SQL errors | latency (s) | tokens | cost |
|---|---|---|---|---|---|---|
| tuning | 367 | 54.8% (49.7% to 59.8%) | 5 | 1.3 / 1.2 / 2.1 | 2,691,855 / 38,827 | $5.77 ($0.0157 per question) |
| held-out | 0 | 0.0% (0.0% to 0.0%) | 0 | 0.0 / 0.0 / 0.0 | 0 / 0 | $0.00 (n/a per question) |
| all | 367 | 54.8% (49.7% to 59.8%) | 5 | 1.3 / 1.2 / 2.1 | 2,691,855 / 38,827 | $5.77 ($0.0157 per question) |

## Tuning: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|
| simple | 105 | 66.7% (57.2% to 75.0%) |
| moderate | 182 | 50.5% (43.3% to 57.7%) |
| challenging | 80 | 48.8% (38.1% to 59.5%) |

## Tuning: by database

| database | n | accuracy (95% CI) |
|---|---|---|
| card_games | 51 | 51.0% (37.7% to 64.1%) |
| debit_card_specializing | 30 | 53.3% (36.1% to 69.8%) |
| european_football_2 | 50 | 58.0% (44.2% to 70.6%) |
| financial | 32 | 56.2% (39.3% to 71.8%) |
| formula_1 | 66 | 47.0% (35.4% to 58.8%) |
| student_club | 48 | 77.1% (63.5% to 86.7%) |
| thrombosis_prediction | 50 | 38.0% (25.9% to 51.8%) |
| toxicology | 40 | 62.5% (47.0% to 75.8%) |

## Held-out: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|

Held-out failures are not listed. They stay unread until the final run (T19).
