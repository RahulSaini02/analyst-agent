"""Run the eval harness against the local Postgres.

Usage:
    uv run python -m scripts.run_eval                 # gold-as-predictions self-check (T3.6)
    uv run python -m scripts.run_eval --fresh         # delete the output file first
    uv run python -m scripts.run_eval --out some/path.jsonl
    uv run python -m scripts.run_eval --condition baseline_a   # all questions, one model call each
    uv run python -m scripts.run_eval --condition baseline_b   # same, with the evidence hint
    uv run python -m scripts.run_eval --condition baseline_c   # hint plus semantic layer

Each record is appended as soon as it is scored, so an interrupted run resumes where it
stopped (rerun the same command). Records go to evals/reports/<condition>_<prompt number>.jsonl,
for example baseline_b_v2.jsonl.

Condition C only runs on databases that have a reviewed semantic layer (semantic_layer/<db>/);
questions from other databases are skipped and the count is printed.

This script prints overall counts and the ids of mismatches. It does not print per-split
accuracy: tuning and held-out numbers are reported separately by the report script (T4.5),
and held-out failures must not be read before the final run (T19).
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from analyst.agents.factory import AGENT_CONFIGS, build_agent_predictor, prediction_from_trace
from analyst.connectors.sql_runner import connect_readonly, run_sql
from analyst.llm.baseline import CONDITIONS, make_single_call_predictor
from analyst.llm.client import AnthropicClient
from analyst.observability.tracing import flush as flush_traces
from analyst.observability.tracing import init_tracing
from analyst.semantic.render import SEMANTIC_LAYER_DIR
from evals.runners.harness import gold_predictor, run_eval
from evals.runners.loader import load_questions, load_unstable_ids
from evals.runners.records import read_records
from evals.runners.split import load_split

ROOT = Path(__file__).parents[1]
REPORTS = ROOT / "evals/reports"
TIMEOUT_MS = 60_000
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_MAX_TOKENS = 2000


def main() -> None:
  parser = argparse.ArgumentParser(description="Score predictions against BIRD Mini-Dev gold.")
  parser.add_argument(
    "--condition", choices=["gold", *sorted(CONDITIONS), *sorted(AGENT_CONFIGS)], default="gold"
  )
  parser.add_argument("--model", default=DEFAULT_MODEL)
  parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
  parser.add_argument("--out", type=Path, default=None, help="default: reports/<name>.jsonl")
  parser.add_argument("--fresh", action="store_true", help="delete the output file first")
  parser.add_argument("--cache", action="store_true", help="schema (and layer) as cached prefix")
  parser.add_argument("--effort", choices=["low", "medium", "high"], default=None)
  parser.add_argument(
    "--thinking", choices=["adaptive", "disabled"], default=None, help="default: client default"
  )
  parser.add_argument(
    "--tuning-only", action="store_true", help="skip held-out databases (no held-out calls)"
  )
  parser.add_argument("--tag", default="", help="suffix for the records file, e.g. haiku55")
  parser.add_argument("--workers", type=int, default=1, help="agent conditions: parallel questions")
  parser.add_argument("--trace-dir", type=Path, default=None, help="agent conditions: trace files")
  parser.add_argument("--chunk", type=int, default=30, help="agent conditions: score every N")
  parser.add_argument(
    "--questions", type=Path, default=None, help="JSON with question_ids to run (CI subset)"
  )
  parser.add_argument(
    "--response-cache", type=Path, default=None, help="agent conditions: replay cache directory"
  )
  parser.add_argument(
    "--cache-only", action="store_true", help="with --response-cache: never call the model"
  )
  parser.add_argument(
    "--no-resume-traces", action="store_true", help="agent conditions: rerun complete traces too"
  )
  args = parser.parse_args()
  init_tracing(environment="evaluation")  # Langfuse traces when its keys are set (T16)
  agent = AGENT_CONFIGS.get(args.condition)
  if args.out is None:
    if args.condition == "gold":
      name = "gold_selfcheck"
    elif agent is not None:
      name = agent.name
    else:
      name = CONDITIONS[args.condition].run_name
    suffix = f"__{args.tag}" if args.tag else ""
    args.out = REPORTS / f"{name}{suffix}.jsonl"

  if args.fresh and args.out.exists():
    args.out.unlink()

  conn = connect_readonly()
  if args.condition in CONDITIONS:
    thinking = {"type": args.thinking} if args.thinking else None
    client = AnthropicClient(
      model=args.model, max_tokens=args.max_tokens, thinking=thinking, effort=args.effort
    )
    predictor = make_single_call_predictor(
      client, conn, CONDITIONS[args.condition], cached=args.cache
    )
  else:
    predictor = gold_predictor

  questions = load_questions()
  needs_layer = agent is not None or (
    args.condition in CONDITIONS and CONDITIONS[args.condition].use_layer
  )
  if needs_layer:
    with_layer = [q for q in questions if (SEMANTIC_LAYER_DIR / q.db_id).is_dir()]
    print(f"no semantic layer, skipped: {len(questions) - len(with_layer)} questions")
    questions = with_layer

  if args.questions is not None:
    wanted = set(json.loads(args.questions.read_text(encoding="utf-8"))["question_ids"])
    questions = [q for q in questions if q.question_id in wanted]
    print(f"question subset {args.questions.name}: {len(questions)} questions")

  if args.tuning_only:
    tuning_dbs = set(load_split().tuning)
    kept = [q for q in questions if q.db_id in tuning_dbs]
    print(f"held-out, skipped: {len(questions) - len(kept)} questions")
    questions = kept

  if agent is not None:
    done = {r.question_id for r in read_records(args.out)} if args.out.exists() else set()
    skip = load_unstable_ids() | done
    todo = [q for q in questions if q.question_id not in skip]
    if args.tuning_only is False:
      print("note: agent conditions need a semantic layer, so only tuning databases run")
    suffix = f"__{args.tag}" if args.tag else ""
    trace_dir = args.trace_dir or ROOT / "evals/traces" / f"{agent.name}{suffix}"
    agent_predict = build_agent_predictor(
      agent,
      model=args.model,
      db_ids=sorted({q.db_id for q in questions}),
      max_tokens=args.max_tokens,
      trace_dir=trace_dir,
      cache_dir=args.response_cache,
      cache_read_only=args.cache_only,
    )
    # Resume: questions whose trace file is complete (same writer prompt) are not run again.
    from_traces = {}
    if not args.no_resume_traces:
      for q in todo:
        p = prediction_from_trace(trace_dir, f"q{q.question_id}", agent)
        if p is not None:
          from_traces[q.question_id] = p
    run_now = [q for q in todo if q.question_id not in from_traces]
    print(
      f"running {len(run_now)} questions with {args.workers} workers, {len(from_traces)} "
      f"resumed from complete traces, traces in {trace_dir}"
    )
    run_one = lambda sql: run_sql(conn, sql, timeout_ms=TIMEOUT_MS)  # noqa: E731
    by_id = {q.question_id: q for q in todo}
    if from_traces:
      run_eval(
        [by_id[i] for i in from_traces],
        lambda q: from_traces[q.question_id],
        run_one,
        args.out,
        excluded_ids=load_unstable_ids(),
      )
    # Score in chunks, so an interrupted run keeps every finished chunk in the records file.
    with ThreadPoolExecutor(args.workers) as pool:
      for start in range(0, len(run_now), args.chunk):
        chunk = run_now[start : start + args.chunk]
        ids = [q.question_id for q in chunk]
        done_chunk = dict(zip(ids, pool.map(agent_predict, chunk), strict=True))
        run_eval(
          chunk,
          lambda q, done_chunk=done_chunk: done_chunk[q.question_id],
          run_one,
          args.out,
          excluded_ids=load_unstable_ids(),
        )
        print(f"scored {min(start + args.chunk, len(run_now))} of {len(run_now)}", flush=True)

    def predictor(q):  # every agent question is in the records file by now
      raise RuntimeError(f"Q{q.question_id} has no agent prediction")

  summary = run_eval(
    questions,
    predictor,
    lambda sql: run_sql(conn, sql, timeout_ms=TIMEOUT_MS),
    args.out,
    excluded_ids=load_unstable_ids(),
  )

  print(f"scored {summary.scored}, matched {summary.matched}, accuracy {summary.accuracy:.1%}")
  print(f"excluded (unstable gold) {summary.excluded}, resumed from file {summary.resumed}")
  print(f"records: {args.out}")
  flush_traces()  # a short-lived process: send queued traces before exiting

  # Held-out ids are never listed: their failures stay unread until the final run (T19).
  tuning = set(load_split().tuning)
  misses = [r.question_id for r in read_records(args.out) if not r.match and r.db_id in tuning]
  if args.condition == "gold" and misses:
    print(f"mismatches: {misses}")
    sys.exit(1)


if __name__ == "__main__":
  main()
