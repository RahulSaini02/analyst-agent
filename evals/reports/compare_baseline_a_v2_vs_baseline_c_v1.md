# Comparison: baseline_a_v2 vs baseline_c_v1

- baseline_a_v2: model claude-sonnet-5-5, prompt baseline_a_v2
- baseline_c_v1: model claude-sonnet-5-5, prompt baseline_c_v1
- Questions are paired by id; only questions scored in both runs are counted.
- The interval is an approximate 95% interval for the paired difference.
- McNemar p is the exact two-sided test on the questions where the runs disagree.

## Summary

| group | n | baseline_a_v2 | baseline_c_v1 | B minus A, points (95% CI) | only B right / only A right | McNemar p |
|---|---|---|---|---|---|---|
| tuning | 367 | 54.0% | 54.8% | +0.8 (-2.4 to +4.1) | 20 / 17 | 0.743 |
| held-out | 0 | 0.0% | 0.0% | +0.0 (+0.0 to +0.0) | 0 / 0 | 1.000 |
| all | 367 | 54.0% | 54.8% | +0.8 (-2.4 to +4.1) | 20 / 17 | 0.743 |

## Tuning: by difficulty

| group | n | baseline_a_v2 | baseline_c_v1 | B minus A, points (95% CI) | only B right / only A right | McNemar p |
|---|---|---|---|---|---|---|
| simple | 105 | 62.9% | 66.7% | +3.8 (-1.4 to +9.0) | 6 / 2 | 0.289 |
| moderate | 182 | 51.6% | 50.5% | -1.1 (-6.1 to +3.9) | 10 / 12 | 0.832 |
| challenging | 80 | 47.5% | 48.8% | +1.3 (-5.2 to +7.7) | 4 / 3 | 1.000 |

## Held-out: by difficulty

| group | n | baseline_a_v2 | baseline_c_v1 | B minus A, points (95% CI) | only B right / only A right | McNemar p |
|---|---|---|---|---|---|---|
| simple | 0 | 0.0% | 0.0% | +0.0 (+0.0 to +0.0) | 0 / 0 | 1.000 |
| moderate | 0 | 0.0% | 0.0% | +0.0 (+0.0 to +0.0) | 0 / 0 | 1.000 |
| challenging | 0 | 0.0% | 0.0% | +0.0 (+0.0 to +0.0) | 0 / 0 | 1.000 |

## Cost and latency

| condition | tokens (in / out) | cost | latency s (mean / p50 / p95) |
|---|---|---|---|
| baseline_a_v2 | 741,158 / 52,754 | $2.01 | 1.1 / 1.0 / 1.9 |
| baseline_c_v1 | 2,691,855 / 38,827 | $5.77 | 1.3 / 1.2 / 2.1 |

Held-out failures are not listed. They stay unread until the final run (T19).
