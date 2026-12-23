# Deploy-Anywhere Data Analyst Agent

A data analyst agent that onboards an unfamiliar database, checks its own SQL results, and tells
you when it is unsure instead of guessing. It is evaluated on BIRD Mini-Dev (500 questions over
11 databases, PostgreSQL).

## How it answers a question

1. **Five candidate queries.** The writer (Claude Opus 5.5 by default) sees the schema and a
   reviewed semantic layer (what columns and stored values mean) and writes 5 SQL candidates.
2. **Run and compare.** Every candidate passes a SELECT-only guard and runs on a read-only
   connection. Candidates that return the same result form a group; the biggest group wins.
3. **Confidence = agreement.** When all 5 agree, the answer is returned as confident. Otherwise it
   comes back flagged, with one clarifying question the user may answer to refine it.
4. **Plain-English answer.** A narrator explains the result. A check in code blocks any number that
   is not in the result, the question or the SQL.

Every run is logged (question, SQL, outcome, confidence, tokens, cost, latency, feedback) for the
admin dashboard, with a trace file per run for replay.

## Results (tuning split, 367 questions, 2026-12-22)

| agent | accuracy (strict) | BIRD set accuracy | answered without a flag | accuracy of those answers (set) |
|---|---|---|---|---|
| Schema + BIRD hint, one call (Sonnet 5.5) | 62.4% | n/a | 100% | n/a |
| Vote agent, Sonnet 5.5 | 58.6% | 62.7% | 67.0% | 73.6% |
| **Vote agent, Opus 5.5 (deployed)** | **80.1%** | **83.7%** | **90.7%** | **86.8% (95% CI 82.7 to 90.0)** |

Tuning numbers only: the 3 held-out databases are sealed until the final run. Every number with
its 95% interval and a verdict per comparison: [evals/reports/results__tuning.md](evals/reports/results__tuning.md).
Analysis, the gold-error audit and caveats (including possible benchmark contamination):
[docs/agent_v_results.md](docs/agent_v_results.md).

## Quickstart

Needs Docker, [uv](https://docs.astral.sh/uv/) and an Anthropic API key.

```bash
make up                                   # Postgres 16 on 127.0.0.1:5433
uv sync
uv run python -m scripts.load_datasets    # BIRD Mini-Dev into Postgres (minidev_0703.zip in data/)
make readonly-role                        # the SELECT-only role every agent query uses
# add the line ANTHROPIC_API_KEY=<your key> to .env (git-ignored)
make app                                  # the app on http://127.0.0.1:8501
```

To onboard your own database, follow [docs/onboarding-playbook.md](docs/onboarding-playbook.md).

## Safety

Enforced in code, in layers ([ADR 0004](docs/adr/0004-safety-layers.md)): requests to change
data or reveal secrets are refused before any model call; a sqlglot guard allows one SELECT and
no system catalogs or risky functions; the `analyst_ro` database role can only read; app queries
fetch at most 10,000 rows; database values reach the narrator as escaped data and it cannot cite
numbers that are not in the result; sensitive columns are masked. `make adversarial` runs the
30-case suite of write attempts, prompt injections and out-of-scope requests.

## The app (`make app`)

- **Ask**: pick a database and ask in plain English. Each answer shows how many candidate queries
  agreed, the answer, the result table (with a chart when the shape suits one), a CSV download,
  the SQL and the steps behind it, and thumbs up or down. Flagged answers offer a question to
  refine them.
- **Admin dashboard**: usage (questions, outcomes, helpful rate, cost, latency, per database,
  clarifications), evaluations (every eval run with intervals, the coverage curve, per-database
  accuracy) and the query log with each question's SQL and feedback.
- **Layer review**: approve or edit the semantic layer (needs the API: `make api`).

Settings (environment variables, all optional): `ANALYST_MODEL` (default `claude-opus-5-5`),
`ANALYST_CONFIG` (default `agent_vu`), `ANALYST_K` (candidates), `ANALYST_THRESHOLD` (agreement
needed to answer without a flag), `ANALYST_NARRATOR_MODEL` (default `claude-haiku-5-5`).

## The API (`make api`, docs at http://127.0.0.1:8000/docs)

| route | what it does |
|---|---|
| `POST /v1/ask` | ask a question (`db_id`, `question`) |
| `POST /v1/ask/{id}/clarify` | answer the agent's question; it runs again with the answer |
| `POST /v1/ask/{id}/skip` | skip a blocking question and get the best attempt, flagged |
| `POST /v1/ask/{id}/feedback` | thumbs up (1) or down (-1) with a note |
| `GET /v1/admin/stats`, `/v1/admin/queries`, `/v1/admin/evals` | dashboard data |
| `/v1/databases/...`, `/v1/decisions`, `/v1/audit` | semantic layer review |

Set `REVIEW_API_KEY` to require an `X-API-Key` header.

## Evaluations

```bash
uv run python -m scripts.run_eval --condition agent_v --model claude-opus-5-5 \
  --max-tokens 8000 --tuning-only --tag opus55 --workers 3
uv run python -m scripts.simulate_f --tag opus55 --threshold 1.0 --write --vu
uv run python -m scripts.judge_run --run agent_vu__opus55 --calibration 40
```

Conditions live in `src/analyst/llm/baseline.py` (single call) and `src/analyst/agents/factory.py`
(agents). Records go to `evals/reports/`; the dashboard reads them.

## Development

```bash
uv run pytest          # all tests (offline: fake models and databases)
uv run ruff check .    # lint
make results           # results table with intervals and verdicts
```

CI runs lint, tests and the offline safety suite on every pull request, and the eval gate on
prompt or agent changes ([docs/ci.md](docs/ci.md)). Decisions: [docs/adr](docs/adr). Demo plan:
[docs/demo-script.md](docs/demo-script.md).

Tracing (Langfuse SDK, [ADR 0005](docs/adr/0005-langfuse-tracing.md)): `make langfuse-up` starts
a local Langfuse on http://localhost:3000 (bound to this machine only, secrets generated into
git-ignored `data/langfuse/langfuse.env`; it needs about 4 GB of Docker memory). Sign up there,
create a project, and add its keys to `.env` as `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`
(the host defaults to the local stack; set `LANGFUSE_BASE_URL` for another). Each question is
then one trace (`answer-question`, grouped by chat session) with the agent run, one generation per
model call (prompt, thinking, tokens, cost), each SQL query as a tool, and the guardrails; eval
runs are traces named `run-agent` in the `evaluation` environment, and thumbs up/down becomes the
score `user-feedback`. `make trace-smoke` sends three test turns without calling the model.
`make langfuse-down` stops it.

Layout: `src/analyst/agents` (graph, candidates and vote, gate, clarify, narrator),
`src/analyst/service` (what the apps call), `src/analyst/observability` (prices, usage log),
`apps/ui` (Streamlit app), `apps/api` (FastAPI), `evals/runners` (scoring, dashboard, judge).
