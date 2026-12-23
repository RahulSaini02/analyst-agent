# Ask threshold (haiku55, 367 tuning questions)

- D = agent_d_noplan: accuracy 43.9%. Asking about everything = agent_d_hint: accuracy 57.2%.
- E(t): keep D's answer if its confidence is at least t, else ask and use the hinted answer.
- silent wrong = an unflagged answer from D that is wrong, as a share of all questions.

| threshold | asked | accuracy | silent wrong (95% CI) |
|---|---|---|---|
| 0.00 (ask only when the critic never accepted) | 2.2% | 43.9% | 55.0% (49.9% to 60.1%) |
| 0.50 | 5.2% | 44.7% | 52.6% (47.5% to 57.6%) |
| 0.60 | 9.5% | 45.5% | 49.0% (44.0% to 54.1%) |
| 0.70 | 23.4% | 48.2% | 38.4% (33.6% to 43.5%) |
| 0.75 | 39.8% | 51.8% | 26.2% (21.9% to 30.9%) |
| 0.78 | 45.5% | 52.3% | 22.3% (18.4% to 26.9%) |
| 0.80 | 46.6% | 52.6% | 21.8% (17.9% to 26.3%) |
| 0.82 | 54.2% | 52.9% | 18.3% (14.6% to 22.5%) |
| 0.85 | 62.7% | 53.4% | 13.9% (10.7% to 17.8%) |
| 0.88 | 81.5% | 55.6% | 6.0% (4.0% to 8.9%) |
| 0.90 | 83.4% | 55.9% | 5.2% (3.3% to 7.9%) |
| 0.95 | 99.2% | 56.9% | 0.5% (0.1% to 2.0%) |
| ask always | 100.0% | 57.2% | 0.0% (0.0% to 1.0%) |

Rule: the highest accuracy asking at most 50% of questions.
Chosen threshold: **0.80**. It asks about 46.6% of questions and reaches 52.6% accuracy with 21.8% silent wrong, which is 65% of the gain from asking everything.
