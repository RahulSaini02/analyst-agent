# Comparison: baseline_a_v2 vs baseline_b_v2

- baseline_a_v2: model claude-sonnet-5-5, prompt baseline_a_v2
- baseline_b_v2: model claude-sonnet-5-5, prompt baseline_a_v2
- Questions are paired by id; only questions scored in both runs are counted.
- The interval is an approximate 95% interval for the paired difference.
- McNemar p is the exact two-sided test on the questions where the runs disagree.

## Summary

| group | n | baseline_a_v2 | baseline_b_v2 | B minus A, points (95% CI) | only B right / only A right | McNemar p |
|---|---|---|---|---|---|---|
| tuning | 367 | 54.0% | 62.4% | +8.4 (+4.6 to +12.3) | 43 / 12 | <0.001 |
| held-out | 130 | 62.3% | 68.5% | +6.2 (+0.2 to +12.1) | 12 / 4 | 0.077 |
| all | 497 | 56.1% | 64.0% | +7.8 (+4.6 to +11.1) | 55 / 16 | <0.001 |

## Tuning: by difficulty

| group | n | baseline_a_v2 | baseline_b_v2 | B minus A, points (95% CI) | only B right / only A right | McNemar p |
|---|---|---|---|---|---|---|
| simple | 105 | 62.9% | 70.5% | +7.6 (+0.8 to +14.4) | 11 / 3 | 0.057 |
| moderate | 182 | 51.6% | 59.9% | +8.2 (+2.8 to +13.7) | 21 / 6 | 0.006 |
| challenging | 80 | 47.5% | 57.5% | +10.0 (+1.1 to +18.9) | 11 / 3 | 0.057 |

## Held-out: by difficulty

| group | n | baseline_a_v2 | baseline_b_v2 | B minus A, points (95% CI) | only B right / only A right | McNemar p |
|---|---|---|---|---|---|---|
| simple | 43 | 83.7% | 81.4% | -2.3 (-10.2 to +5.5) | 1 / 2 | 1.000 |
| moderate | 65 | 60.0% | 64.6% | +4.6 (-3.3 to +12.5) | 5 / 2 | 0.453 |
| challenging | 22 | 27.3% | 54.5% | +27.3 (+8.7 to +45.9) | 6 / 0 | 0.031 |

## Cost and latency

| condition | tokens (in / out) | cost | latency s (mean / p50 / p95) |
|---|---|---|---|
| baseline_a_v2 | 741,158 / 52,754 | $2.01 | 1.1 / 1.0 / 1.9 |
| baseline_b_v2 | 771,711 / 51,540 | $2.06 | 1.2 / 1.1 / 1.9 |

Held-out failures are not listed. They stay unread until the final run (T19).
