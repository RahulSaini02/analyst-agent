# Report: baseline_c2_v1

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
| tuning | 367 | 60.2% (55.1% to 65.1%) | 1 | 1.2 / 1.2 / 1.9 | 2,714,843 / 37,222 | $5.80 ($0.0158 per question) |
| held-out | 0 | 0.0% (0.0% to 0.0%) | 0 | 0.0 / 0.0 / 0.0 | 0 / 0 | $0.00 (n/a per question) |
| all | 367 | 60.2% (55.1% to 65.1%) | 1 | 1.2 / 1.2 / 1.9 | 2,714,843 / 37,222 | $5.80 ($0.0158 per question) |

## Tuning: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|
| simple | 105 | 70.5% (61.2% to 78.4%) |
| moderate | 182 | 57.1% (49.9% to 64.1%) |
| challenging | 80 | 53.8% (42.9% to 64.3%) |

## Tuning: by database

| database | n | accuracy (95% CI) |
|---|---|---|
| card_games | 51 | 56.9% (43.3% to 69.5%) |
| debit_card_specializing | 30 | 56.7% (39.2% to 72.6%) |
| european_football_2 | 50 | 68.0% (54.2% to 79.2%) |
| financial | 32 | 56.2% (39.3% to 71.8%) |
| formula_1 | 66 | 54.5% (42.6% to 66.0%) |
| student_club | 48 | 79.2% (65.7% to 88.3%) |
| thrombosis_prediction | 50 | 50.0% (36.6% to 63.4%) |
| toxicology | 40 | 60.0% (44.6% to 73.7%) |

## Held-out: by difficulty

| difficulty | n | accuracy (95% CI) |
|---|---|---|

Held-out failures are not listed. They stay unread until the final run (T19).
