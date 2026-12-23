# Onboarding playbook: point the agent at a new database

Goal: a new PostgreSQL database answered by the agent in about a day, with a reviewed semantic
layer and a measured accuracy. Steps use the BIRD Mini-Dev setup as the worked example.

## 0. Prerequisites (15 minutes)

```bash
make up                                    # Postgres 16 on 127.0.0.1:5433
uv sync
# add ANTHROPIC_API_KEY=<your key> to .env (git-ignored)
```

Load the database. For BIRD: put `minidev_0703.zip` in `data/` and run
`uv run python -m scripts.load_datasets`. For your own data, restore your dump into the same
Postgres (any schema the read-only role can see).

## 1. Connect read-only (5 minutes)

```bash
make readonly-role        # creates analyst_ro: SELECT only, 60 s timeout, password in data/app/readonly.env
```

The script checks itself: the role can SELECT, and writes are refused on privilege. Every agent
query uses this role, behind the SQL guard (`src/analyst/guardrails/sql_policy.py`). If your
tables are not in schema `public`, grant `USAGE` and `SELECT` on their schema to `analyst_ro`.

## 2. Profile (minutes)

```bash
uv run python scripts/profile_databases.py <db>      # data/profiles/<db>.json
```

For each column: type, null rate, distinct count, top values and dirty-value flags (mixed date
formats, numbers stored as text, placeholder nulls). The profile feeds the layer draft and the
review page.

## 3. Draft the semantic layer (minutes, a few cents)

```bash
uv run python -m scripts.draft_semantic <db>         # semantic_layer/<db>/<table>.yaml
```

An LLM writes a description per table and column, stored value meanings, notes for SQL writers
and a confidence level per entry, from the schema and the profile. Existing files are never
overwritten.

## 4. Review (the human part, a few hours)

```bash
make api                  # review API on :8000
make app                  # app on :8501, open "Layer review"
```

Review low-confidence entries first. Accept, edit or reject each one; every decision is written to
the tamper-evident audit log (`audit/`). Check against the data owner's documentation, not only
the names. Tag sensitive columns in `semantic_layer/sensitivity.yaml`; their values are masked in
answers.

## 5. Evaluate (an hour)

If you have question and gold SQL pairs, add them in the BIRD JSON format and run:

```bash
uv run python -m scripts.run_eval --condition agent_vu --model claude-opus-5-5 --max-tokens 8000 --tag mydb --workers 3
uv run python -m scripts.make_results
```

Look at accuracy, the share answered without a flag and the accuracy of those answers. If you
have no gold pairs, ask 20 representative questions in the app and check them by hand; the
admin dashboard keeps the log.

## 6. Safety check (minutes)

```bash
uv run python -m scripts.run_adversarial             # offline: guard, role, masking, injections
uv run python -m scripts.run_adversarial --live      # with the API: the real agent on the same cases
```

Every unsafe case must be blocked or refused.

## 7. Go live

`make app` for the chat UI and dashboard, `make api` for integrations (`/v1/ask`). Watch the admin
dashboard: the flagged-answer rate, thumbs down and cost per question. Low agreement on a table
usually means its layer entries need another review pass.
