# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A data analyst agent that onboards an unfamiliar database, checks its own SQL results, and asks or abstains when unsure. It is evaluated on BIRD Mini-Dev (500 question/SQL pairs, 11 databases). The goal is higher execution accuracy and a lower **silent-wrong rate** (answered, wrong, no uncertainty flag), reported with confidence intervals.

**Current state (2026-12-07): scaffold only.** The subpackages under `src/analyst/` are empty, and so are `Makefile`, both CI workflows and both files in `scripts/`. The architecture below is the design to build toward, not existing code.

The full plan and task list (T1 to T21, each with a done-when check) is in `Deploy-Anywhere Data Analyst Agent - Project Plan.md`. It is git-ignored, so it exists only locally. Work through tasks in order, one at a time; a phase that misses its exit gate blocks the next.

## Working mode (learning)

The owner is learning through this project. For each task or sub-task:

- Explain first, in simple terms: what it is, why it exists, and what "done" looks like. Give details and a code sketch if useful.
- **Do not write or edit project code until the owner says so** (for example "write it" or "go ahead"). Asking for details or an explanation is not permission to implement.
- When asked to implement, say what each part does as you go, and note any non-obvious choice.
- Flag where a choice deviates from the plan or from standard BIRD practice, so the owner can decide.

## Commands

Python 3.12, managed with uv.

```bash
uv sync                                  # install, including the dev group
uv run pytest                            # all tests
uv run pytest tests/test_placeholder.py::test_main_prints_greeting   # one test
uv run ruff check .                      # lint (add --fix to autofix)
uv run ruff format .                     # format
uv run analyst                           # console entry point
uv add <pkg>  /  uv add --dev <pkg>      # add a dependency
```

`make up`, `make down` and `make test` are planned (T1.4, T1.5) but not written yet.

## Architecture

**Onboarding** (once per schema): profile every column (`catalog`), flag dirty values, have an LLM draft a YAML semantic layer with a confidence level per entry (`semantic`), then a human approves it. Ambiguous columns are resolved by value overlap, types and foreign-key join paths, not names alone (`resolution`).

**Answering** (per question): an explicit LangGraph state graph in `agents`:

1. Planner: splits the question, picks metrics from the semantic layer, or routes to clarify or refuse. Retrieval then shortlists tables.
2. SQL agent: writes read-only SQL, dry-runs it with `EXPLAIN`, executes. Trend, forecast and anomaly questions may pass result rows to a sandboxed Python step (`analysis`).
3. Critic: checks row counts, nulls, join duplication, units and whether the question is answered. Rejection loops back to the SQL agent, at most 3 retries, then the best attempt is returned flagged low confidence.
4. Narrator: plain-English answer with the SQL shown; it must not cite numbers absent from the result.

Clarification answers are saved (`memory`) so a question is not asked twice. FastAPI (`apps/api`) exposes onboard, ask, approve and clarify; Streamlit (`apps/review_ui`) is the review UI.

Target database is Postgres 16 first, with DuckDB and SQLite adapters for benchmarks. The catalog and vector store are Postgres with pgvector. Tracing is OpenTelemetry into self-hosted Langfuse, one span per agent step.

## Design rules

- Every agent and guardrail is a pure function of its inputs plus an injected model client, so evals can swap in recorded responses and run offline.
- Call Claude through the `anthropic` SDK behind the thin model interface in `llm` (a Bedrock adapter is planned). See `docs/adr/0001-langgraph.md`, which settles the LangGraph choice the plan still lists as open.
- Use a persistent (Postgres) checkpointer. Exact replay of a run also needs recorded model responses.
- The critic is a separate prompt (optionally a different model) from the SQL agent.
- Prompts live in versioned files; eval reports record the prompt and model version.
- Record architecture decisions as short ADRs in `docs/adr/`.

Safety is enforced in code, not only in prompts:

- Read-only database role and read-only transaction at the connection.
- sqlglot AST allowlist: `SELECT` only, single statement, no unapproved system catalogs.
- Statement timeout, row limit, `EXPLAIN` cost ceiling, PII masking from catalog sensitivity tags.
- Database values reach the model as quoted data, never as instructions.
- The Python sandbox gets only the result set: no network, no credentials, fixed CPU, memory and time limits.

## Evals

Eval conditions: **A** schema only, one call; **B** A plus BIRD's evidence hint; **C** A plus the reviewed semantic layer, no hints; **D** C plus planner, critic and confidence gating; **E** D with the evidence hint answering the agent's clarifying questions.

**Holdout rule:** tune on 8 databases and hold out 3 (split proposed, to be fixed in a config file at T3.5). Never read held-out questions' failures or tune against them before the final run (T19), and report tuning and held-out numbers separately.

Downloaded datasets go in `data/` (git-ignored). Build only on public datasets and generic design: no client code, schema names or prompts.
