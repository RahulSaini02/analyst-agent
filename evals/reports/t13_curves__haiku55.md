# T13: silent-wrong rate and coverage-accuracy curves (haiku55)

- Questions: 367 tuning questions scored in every run shown. Held-out is not used.
- Silent wrong = an answer returned with no uncertainty flag (outcome answered, or a single-call run) that does not match the gold result. Low-confidence answers, abstentions, questions to the user and failed queries are visible to the user, so they are not silent.
- Coverage = share of all questions answered at or above the confidence threshold. Accuracy = share of those answers that are right.

## Silent-wrong rate

| condition | accuracy | silent wrong (95% CI) | wrong share of unflagged answers | outcomes | asked | cost |
|---|---|---|---|---|---|---|
| A | 41.1% | 58.9% (53.8% to 63.8%) | 58.9% | answered* 367 | 0 | $0.08 |
| B | 51.2% | 48.8% (43.7% to 53.9%) | 48.8% | answered* 367 | 0 | $0.08 |
| C | 42.5% | 57.5% (52.4% to 62.4%) | 57.5% | answered* 367 | 0 | $0.12 |
| C2 | 56.4% | 43.6% (38.6% to 48.7%) | 43.6% | answered* 367 | 0 | $0.12 |
| T11 | 36.5% | 62.4% (57.3% to 67.2%) | 63.1% | answered 363, abstained 4 | 0 | $0.45 |
| noplan | 42.8% | 57.2% (52.1% to 62.2%) | 57.2% | answered 367 | 0 | $0.14 |
| tables | 42.8% | 55.9% (50.7% to 60.9%) | 56.6% | answered 362, abstained 5 | 0 | $0.46 |
| P2 | 42.0% | 55.9% (50.7% to 60.9%) | 57.1% | answered 359, abstained 8 | 0 | $0.43 |
| D+plan | 42.8% | 54.5% (49.4% to 59.5%) | 56.0% | answered 357, low_confidence 6, abstained 4 | 0 | $0.69 |
| D | 42.8% | 55.0% (49.9% to 60.1%) | 56.3% | answered 359, low_confidence 8 | 0 | $0.36 |
| D+hint | 57.2% | 42.5% (37.6% to 47.6%) | 42.6% | answered 366, low_confidence 1 | 0 | $0.31 |
| E | 51.5% | 35.7% (31.0% to 40.7%) | 44.3% | answered 296, low_confidence 67, abstained 4 | 170 | $0.58 |

*answered\* = a single-call run, which always answers unflagged.

## Paired comparisons

| comparison | n | second minus first, points (95% CI) | only second / only first | p |
|---|---|---|---|---|
| D vs C (the loop and critic) | 367 | +0.3 (-2.5 to +3.0) | 14 / 13 | 1.000 |
| D vs no-critic loop | 367 | +0.0 (-2.5 to +2.5) | 11 / 11 | 1.000 |
| E vs D (asking) | 367 | +8.7 (+5.0 to +12.5) | 42 / 10 | <0.001 |
| E vs C | 367 | +9.0 (+5.1 to +12.8) | 44 / 11 | <0.001 |
| E vs B (hint on every question) | 367 | +0.3 (-3.7 to +4.2) | 28 / 27 | 1.000 |
| D+hint vs C2 (loop and critic with the hint) | 367 | +0.8 (-2.0 to +3.6) | 15 / 12 | 0.701 |

## Coverage and accuracy by confidence threshold

| coverage | D: accuracy (threshold) | E: accuracy (threshold) |
|---|---|---|
| 100.0% | 42.9% (0.00) | 51.6% (0.00) |
| 90.0% | 49.0% (0.62) | 53.9% (0.70) |
| 80.0% | 49.0% (0.62) | 56.0% (0.80) |
| 70.0% | 56.6% (0.75) | 60.4% (0.82) |
| 60.0% | 59.0% (0.78) | 63.9% (0.85) |
| 50.0% | 60.1% (0.82) | 63.9% (0.85) |
| 40.0% | 62.8% (0.85) | 67.2% (0.86) |
| 30.0% | 65.2% (0.86) | 72.2% (0.87) |

![coverage against accuracy](t13_curves__haiku55.svg)

Dots are single-call conditions, which answer everything (coverage 100%).

