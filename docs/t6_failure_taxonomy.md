# T6 failure taxonomy

50 wrong answers from condition B (`baseline_b_v2`), tuning databases only. The plan says condition A.
Labels are one reviewer's judgment (AI-assisted), one per question; `gold_suspect` cases should be spot-checked.

| label | count | share | where_to_improve |
|---|---|---|---|
| gold_suspect | 18 | 36% | eval notes, not the agent |
| extra_columns | 12 | 24% | SQL prompt rule, critic |
| ambiguous_question | 4 | 8% | clarify path |
| wrong_column | 4 | 8% | semantic layer, column resolution |
| value_format | 3 | 6% | SQL prompt rule |
| bad_aggregation | 2 | 4% | critic: duplicate check |
| bad_join | 2 | 4% | foreign-key join paths |
| dirty_value | 2 | 4% | profiler dirty-value flags |
| tie_order | 2 | 4% | eval hygiene |
| runtime_error | 1 | 2% | dry run and retry loop |

- Top two causes overall: `gold_suspect`, `extra_columns`
- Top two where the model is at fault: `extra_columns`, `wrong_column`

Per-question labels: `evals/reports/t6_labels.csv`. Notebook: `scripts/t6_eda.ipynb`.
