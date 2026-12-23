# CI and the eval gate (T17)

## Workflows

- `.github/workflows/ci.yml`, every push to main and every pull request: `ruff check`, the offline
  test suite and the offline adversarial suite. No API key, data or database needed.
- `.github/workflows/evals.yml`:
  - pull requests that touch prompts, agent code, the semantic layer or eval config: load BIRD
    into a Postgres service, run the deployed agent (`agent_vu`, Opus 5.5) on the fixed
    50-question subset (`evals/config/ci_subset.json`) and fail when strict accuracy is more than
    `max_drop` below the baseline in `evals/config/ci_baseline.json` (`scripts/ci_gate.py`)
  - nightly at 07:00 UTC: the full tuning split, only when the repository variable
    `NIGHTLY_EVALS` is `true` (about 11 USD per run with Opus)

## One-time setup in GitHub

1. Settings, Secrets and variables, Actions, Secrets: add `ANTHROPIC_API_KEY`.
2. Variables: add `BIRD_MINIDEV_URL`, the download URL of `minidev_0703.zip`. Until it is set,
   the eval jobs are skipped, so pull requests are not blocked before setup.
3. Optional: variable `NIGHTLY_EVALS` = `true` to turn on the nightly run.

## The response cache (T17.2)

`--response-cache evals/cache/responses` stores every model reply under a hash of the model,
settings, system prompt, cached prefix and question. A repeated prompt replays the recorded
reply; the 5 candidate samples of one question replay as the same 5. So an unchanged pull request
costs nothing, and a changed prompt calls the model only where the prompt changed.

Record it once the API is available, then commit `evals/cache/responses`:

```bash
uv run python -m scripts.run_eval --condition agent_vu --model claude-opus-5-5 --max-tokens 8000 \
  --tuning-only --questions evals/config/ci_subset.json --response-cache evals/cache/responses \
  --out evals/reports/ci_subset.jsonl --fresh --workers 3
uv run python -m scripts.ci_gate evals/reports/ci_subset.jsonl
```

`--cache-only` never calls the model and fails on a missing reply.

## The threshold (T17.4, still to measure)

The baseline is the deployed run on the subset: 86.0% (43 of 50). `max_drop` is a provisional
0.06 (3 questions). To set it from data: run the subset 3 times without the cache (sampling
changes the candidates), take the largest gap between runs, and set `max_drop` a little above it.

## The deliberate failure (T17.6, still to do)

Open a pull request that breaks the writer prompt, for example by deleting the "Answer shape"
section of `src/analyst/prompts/sql_writer_v2.md`. The eval job should call the model for the
changed prompt and fail the gate. Close the pull request without merging.
