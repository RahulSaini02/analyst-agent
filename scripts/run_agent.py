"""Run the agent on one benchmark question, record it, and replay it from the recording (T11.6).

Usage:
  uv run python -m scripts.run_agent --condition agent_t11 --question-id 100 --out-dir runs/demo
      Runs live (Haiku), writes runs/demo/q100.jsonl (the trace) and q100.cassette.jsonl (every
      model and database call).
  uv run python -m scripts.run_agent --condition agent_t11 --question-id 100 --out-dir runs/demo \
      --replay
      Runs the same graph with no model calls, serving the recorded responses, and checks that
      the new trace matches the recorded one step by step.

Replay still opens the local database once to read the schema text.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from analyst.agents.factory import AGENT_CONFIGS, build_agent_predictor
from analyst.agents.trace import read_trace
from analyst.connectors.sql_runner import connect_readonly, run_sql
from analyst.llm.cassette import (
  Cassette,
  RecordingClient,
  RecordingRunner,
  ReplayClient,
  ReplayRunner,
)
from analyst.llm.client import AnthropicClient
from evals.runners.loader import load_questions


def main() -> int:
  parser = argparse.ArgumentParser(description="Record or replay one agent run.")
  parser.add_argument("--condition", choices=sorted(AGENT_CONFIGS), default="agent_d")
  parser.add_argument("--question-id", type=int, required=True)
  parser.add_argument("--out-dir", type=Path, required=True)
  parser.add_argument("--replay", action="store_true")
  parser.add_argument("--model", default="claude-haiku-5-5")
  args = parser.parse_args()

  question = next(q for q in load_questions() if q.question_id == args.question_id)
  config = AGENT_CONFIGS[args.condition]
  cassette = Cassette(args.out_dir / f"q{question.question_id}.cassette.jsonl")
  trace_path = args.out_dir / f"q{question.question_id}.jsonl"

  if args.replay:
    recorded = read_trace(trace_path)  # read before the replay overwrites the trace file
    client = ReplayClient(cassette)
    # the recording holds model and database calls in one list: each replayer reads its own kind
    client.queue = [e for e in client.queue if e["kind"] != "sql"]
    runner = ReplayRunner(cassette)
    runner.queue = [e for e in runner.queue if e["kind"] == "sql"]

    def make_client(effort):
      return client

  else:
    cassette.path.unlink(missing_ok=True)
    conn = connect_readonly()
    runner = RecordingRunner(lambda sql: run_sql(conn, sql, timeout_ms=60_000), cassette)

    def make_client(effort):
      live = AnthropicClient(
        model=args.model, max_tokens=8000, thinking={"type": "adaptive"}, effort=effort
      )
      return RecordingClient(live, cassette)

  predict = build_agent_predictor(
    config,
    model=args.model,
    db_ids=[question.db_id],
    trace_dir=args.out_dir,
    client_factory=make_client,
    runner=runner,
  )
  prediction = predict(question)
  print(f"outcome: {prediction.outcome}, retries: {prediction.retries}")
  print(f"sql: {prediction.sql}")

  new = read_trace(trace_path)
  if args.replay:
    old_summaries = [s.summary for s in recorded["steps"]]
    new_summaries = [s.summary for s in new["steps"]]
    same = old_summaries == new_summaries and recorded["final"]["final_sql"] == prediction.sql
    verdict = "MATCHES" if same else "DIFFERS FROM"
    print(f"replay {verdict} the recorded trace ({len(new_summaries)} steps)")
    return 0 if same else 1
  for step in new["steps"]:
    print(f"  {step.index} {step.node:9s} {step.summary[:100]}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
