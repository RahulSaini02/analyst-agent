# Comparison: baseline_b_v2 vs baseline_c_v1

- baseline_b_v2: model claude-sonnet-5-5, prompt baseline_a_v2
- baseline_c_v1: model claude-sonnet-5-5, prompt baseline_c_v1
- Questions are paired by id; only questions scored in both runs are counted.
- The interval is an approximate 95% interval for the paired difference.
- McNemar p is the exact two-sided test on the questions where the runs disagree.

## Summary

| group | n | baseline_b_v2 | baseline_c_v1 | B minus A, points (95% CI) | only B right / only A right | McNemar p |
|---|---|---|---|---|---|---|
| tuning | 367 | 62.4% | 54.8% | -7.6 (-11.7 to -3.6) | 16 / 44 | <0.001 |
| held-out | 0 | 0.0% | 0.0% | +0.0 (+0.0 to +0.0) | 0 / 0 | 1.000 |
| all | 367 | 62.4% | 54.8% | -7.6 (-11.7 to -3.6) | 16 / 44 | <0.001 |

## Tuning: by difficulty

| group | n | baseline_b_v2 | baseline_c_v1 | B minus A, points (95% CI) | only B right / only A right | McNemar p |
|---|---|---|---|---|---|---|
| simple | 105 | 70.5% | 66.7% | -3.8 (-9.7 to +2.0) | 3 / 7 | 0.344 |
| moderate | 182 | 59.9% | 50.5% | -9.3 (-15.6 to -3.1) | 9 / 26 | 0.006 |
| challenging | 80 | 57.5% | 48.8% | -8.7 (-18.0 to +0.5) | 4 / 11 | 0.118 |

## Held-out: by difficulty

| group | n | baseline_b_v2 | baseline_c_v1 | B minus A, points (95% CI) | only B right / only A right | McNemar p |
|---|---|---|---|---|---|---|
| simple | 0 | 0.0% | 0.0% | +0.0 (+0.0 to +0.0) | 0 / 0 | 1.000 |
| moderate | 0 | 0.0% | 0.0% | +0.0 (+0.0 to +0.0) | 0 / 0 | 1.000 |
| challenging | 0 | 0.0% | 0.0% | +0.0 (+0.0 to +0.0) | 0 / 0 | 1.000 |

## Cost and latency

| condition | tokens (in / out) | cost | latency s (mean / p50 / p95) |
|---|---|---|---|
| baseline_b_v2 | 771,711 / 51,540 | $2.06 | 1.2 / 1.1 / 1.9 |
| baseline_c_v1 | 2,691,855 / 38,827 | $5.77 | 1.3 / 1.2 / 2.1 |

Held-out failures are not listed. They stay unread until the final run (T19).
