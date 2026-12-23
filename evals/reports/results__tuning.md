# Results with intervals, tuning split (2026-12-23)

BIRD Mini-Dev, PostgreSQL, 8 tuning databases (367 scored questions). Held-out databases
are sealed until the final run. 95% bootstrap intervals (2,000 resamples, fixed seed) in
brackets.
Strict accuracy is the headline. Silent wrong = answered with no flag and wrong.

| run | n | accuracy | BIRD set | silent wrong | unflagged | accuracy of unflagged |
|---|---|---|---|---|---|---|
| A: schema only, Haiku 5.5 | 367 | 41.1% (36.2 to 46.0) | n/a | 58.9% (54.0 to 63.8) | 100.0% | 41.1% (36.2 to 46.0) |
| B: schema + BIRD hint, Haiku 5.5 | 367 | 51.2% (46.6 to 56.4) | n/a | 48.8% (43.6 to 53.4) | 100.0% | 51.2% (46.6 to 56.4) |
| C: schema + semantic layer, Haiku 5.5 | 367 | 42.5% (37.6 to 47.4) | n/a | 57.5% (52.6 to 62.4) | 100.0% | 42.5% (37.6 to 47.4) |
| C2: layer + hint, Haiku 5.5 | 367 | 56.4% (51.2 to 61.3) | n/a | 43.6% (38.7 to 48.8) | 100.0% | 56.4% (51.2 to 61.3) |
| D: loop + critic, Haiku 5.5 | 367 | 42.8% (37.9 to 48.0) | n/a | 55.0% (50.1 to 59.9) | 97.8% | 43.7% (38.8 to 48.9) |
| E: D + clarification, Haiku 5.5 | 367 | 51.5% (46.3 to 56.4) | n/a | 35.7% (30.8 to 40.6) | 80.7% | 55.7% (50.0 to 61.3) |
| A: schema only, Sonnet 5.5 | 367 | 54.0% (48.5 to 59.1) | n/a | 46.0% (40.9 to 51.5) | 100.0% | 54.0% (48.5 to 59.1) |
| B: schema + BIRD hint, Sonnet 5.5 | 367 | 62.4% (57.8 to 67.3) | n/a | 37.6% (32.7 to 42.2) | 100.0% | 62.4% (57.8 to 67.3) |
| C: schema + semantic layer, Sonnet 5.5 | 367 | 54.8% (49.6 to 59.7) | n/a | 45.2% (40.3 to 50.4) | 100.0% | 54.8% (49.6 to 59.7) |
| C2: layer + hint, Sonnet 5.5 | 367 | 60.2% (55.3 to 65.1) | n/a | 39.8% (34.9 to 44.7) | 100.0% | 60.2% (55.3 to 65.1) |
| V: 5 candidates + vote, Sonnet 5.5 | 367 | 58.6% (53.4 to 63.8) | 62.7% (57.8 to 67.8) | 29.7% (25.1 to 34.6) | 83.1% | 64.3% (58.6 to 69.7) |
| V + hint on every question, Sonnet 5.5 | 367 | 65.4% (60.5 to 70.3) | 70.0% (65.4 to 74.7) | 27.2% (22.6 to 32.2) | 88.0% | 69.0% (63.7 to 74.0) |
| F: vote, ask first (from V and V+hint), Sonnet 5.5 | 367 | 63.5% (58.6 to 68.4) | 67.6% (62.7 to 72.2) | 26.4% (22.1 to 31.1) | 85.3% | 69.0% (63.7 to 74.1) |
| V: 5 candidates + vote, Opus 5.5 | 367 | 80.1% (76.0 to 83.9) | 83.7% (79.8 to 87.2) | 18.8% (15.0 to 22.9) | 96.2% | 80.5% (76.2 to 84.4) |
| V + hint on every question, Opus 5.5 | 367 | 79.6% (75.2 to 83.4) | 83.1% (79.0 to 86.9) | 19.1% (15.3 to 23.2) | 96.5% | 80.2% (76.0 to 84.1) |
| F: vote, ask first (from V and V+hint), Opus 5.5 | 367 | 79.6% (75.2 to 83.7) | 83.4% (79.3 to 86.9) | 19.6% (15.5 to 24.0) | 97.3% | 79.8% (75.6 to 84.0) |
| VU: vote, flag unless all agree (deployed), Opus 5.5 | 367 | 80.1% (76.0 to 84.2) | 83.7% (79.8 to 87.2) | 15.5% (12.0 to 19.3) | 90.7% | 82.9% (78.7 to 86.8) |

## Comparisons (paired, same questions, strict accuracy)

- **what the BIRD hint buys (Sonnet).** B: schema + BIRD hint, Sonnet 5.5 vs A: schema only, Sonnet 5.5: +8.4 points (95% CI +4.6 to +12.3), p < 0.001. The difference is real: B: schema + BIRD hint, Sonnet 5.5 is more accurate (43 questions only B: schema + BIRD hint, Sonnet 5.5 got right, 12 only A: schema only, Sonnet 5.5).
- **what the semantic layer buys (Sonnet).** C: schema + semantic layer, Sonnet 5.5 vs A: schema only, Sonnet 5.5: +0.8 points (95% CI -2.5 to +4.4), p = 0.74. Not shown to differ: the interval includes zero or the test is not significant.
- **layer vs hint (Sonnet).** C: schema + semantic layer, Sonnet 5.5 vs B: schema + BIRD hint, Sonnet 5.5: -7.6 points (95% CI -11.7 to -3.8), p < 0.001. The difference is real: B: schema + BIRD hint, Sonnet 5.5 is more accurate (16 questions only C: schema + semantic layer, Sonnet 5.5 got right, 44 only B: schema + BIRD hint, Sonnet 5.5).
- **the critic loop (D) over C (Haiku).** D: loop + critic, Haiku 5.5 vs C: schema + semantic layer, Haiku 5.5: +0.3 points (95% CI -2.5 to +3.0), p = 1.00. Not shown to differ: the interval includes zero or the test is not significant.
- **asking first (E) over D (Haiku).** E: D + clarification, Haiku 5.5 vs D: loop + critic, Haiku 5.5: +8.7 points (95% CI +5.2 to +12.3), p < 0.001. The difference is real: E: D + clarification, Haiku 5.5 is more accurate (42 questions only E: D + clarification, Haiku 5.5 got right, 10 only D: loop + critic, Haiku 5.5).
- **the vote agent over C (Sonnet).** V: 5 candidates + vote, Sonnet 5.5 vs C: schema + semantic layer, Sonnet 5.5: +3.8 points (95% CI +0.5 to +7.1), p = 0.04. The difference is real: V: 5 candidates + vote, Sonnet 5.5 is more accurate (27 questions only V: 5 candidates + vote, Sonnet 5.5 got right, 13 only C: schema + semantic layer, Sonnet 5.5).
- **asking first (F) over V (Sonnet).** F: vote, ask first (from V and V+hint), Sonnet 5.5 vs V: 5 candidates + vote, Sonnet 5.5: +4.9 points (95% CI +2.5 to +7.6), p < 0.001. The difference is real: F: vote, ask first (from V and V+hint), Sonnet 5.5 is more accurate (23 questions only F: vote, ask first (from V and V+hint), Sonnet 5.5 got right, 5 only V: 5 candidates + vote, Sonnet 5.5).
- **Opus over Sonnet, same vote agent.** V: 5 candidates + vote, Opus 5.5 vs V: 5 candidates + vote, Sonnet 5.5: +21.5 points (95% CI +17.2 to +25.9), p < 0.001. The difference is real: V: 5 candidates + vote, Opus 5.5 is more accurate (80 questions only V: 5 candidates + vote, Opus 5.5 got right, 1 only V: 5 candidates + vote, Sonnet 5.5).
- **layer only vs layer + hint (Opus).** V: 5 candidates + vote, Opus 5.5 vs V + hint on every question, Opus 5.5: +0.5 points (95% CI -2.2 to +3.0), p = 0.85. Not shown to differ: the interval includes zero or the test is not significant.
- **asking first (F) over V (Opus).** F: vote, ask first (from V and V+hint), Opus 5.5 vs V: 5 candidates + vote, Opus 5.5: -0.5 points (95% CI -1.9 to +0.5), p = 0.69. Not shown to differ: the interval includes zero or the test is not significant.
