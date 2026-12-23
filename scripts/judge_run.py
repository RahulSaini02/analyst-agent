"""Judge the mismatches of one eval run with an LLM, and report adjudicated accuracy.

Usage:
  uv run python -m scripts.judge_run --run agent_f_sim__opus55 [--model claude-opus-5-5]
  uv run python -m scripts.judge_run --run agent_f_sim__opus55 --calibration 40
  uv run python -m scripts.judge_run --run agent_f_sim__opus55 --agreement path/to/labelled.csv

Judgements are appended to evals/reports/<run>.judged.jsonl, so a rerun only judges what is new.
--calibration N writes a CSV of N judged questions with an empty human_label column. A person
fills it with agent_correct, both_acceptable, agent_wrong or unclear; --agreement then reports how
often the judge agrees with them. The adjudicated score stays "unverified" until that is done.
Tuning questions only: held-out questions are never judged before the final run (T19).
"""

from __future__ import annotations

import argparse
import csv
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from analyst.agents.factory import ThreadRunner
from analyst.agents.tools import split_schema
from analyst.catalog.schema_text import schema_text
from analyst.connectors.sql_runner import connect_readonly
from analyst.llm.client import AnthropicClient
from analyst.observability.pricing import cost_usd
from evals.runners.dashboard import REPORTS_DIR, tuning_records
from evals.runners.judge import (
  COUNTS_AS_RIGHT,
  LABELS,
  adjudicate,
  append_judgement,
  judgement_path,
  make_judge,
  read_judgements,
)
from evals.runners.loader import load_questions


def agreement(path: Path, judgements: dict) -> None:
  rows = list(csv.DictReader(path.open(encoding="utf-8")))
  pairs = [
    (judgements[int(r["question_id"])].label, r["human_label"].strip())
    for r in rows
    if r.get("human_label", "").strip() in LABELS and int(r["question_id"]) in judgements
  ]
  if not pairs:
    print("no labelled rows found")
    return
  same = sum(a == b for a, b in pairs)
  right = lambda label: label in COUNTS_AS_RIGHT  # noqa: E731
  same_binary = sum(right(a) == right(b) for a, b in pairs)
  print(f"labelled rows: {len(pairs)}")
  print(f"exact label agreement: {same / len(pairs):.1%}")
  print(f"agreement on right vs wrong: {same_binary / len(pairs):.1%}")
  judge_right = sum(right(a) for a, _ in pairs)
  both_right = sum(right(a) and right(b) for a, b in pairs)
  if judge_right:
    print(f"precision of the judge's 'right' calls: {both_right / judge_right:.1%}")


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  parser.add_argument("--run", required=True, help="records file stem in evals/reports")
  parser.add_argument("--model", default="claude-opus-5-5")
  parser.add_argument("--workers", type=int, default=4)
  parser.add_argument("--calibration", type=int, default=0)
  parser.add_argument("--agreement", type=Path, default=None)
  args = parser.parse_args()

  records_path = REPORTS_DIR / f"{args.run}.jsonl"
  out = judgement_path(records_path)
  records = tuning_records(records_path)
  judgements = read_judgements(out)
  if args.agreement:
    agreement(args.agreement, judgements)
    return

  questions = {q.question_id: q for q in load_questions()}
  todo = [
    r
    for r in records
    if not (r.match or r.set_match) and r.question_id not in judgements and r.predicted_sql.strip()
  ]
  if todo:
    conn = connect_readonly()
    schemas = {db: split_schema(schema_text(db, conn)) for db in {r.db_id for r in todo}}
    conn.close()
    client = AnthropicClient(
      model=args.model, max_tokens=4000, thinking={"type": "adaptive"}, effort="medium"
    )
    judge = make_judge(client, ThreadRunner(), schemas.__getitem__)
    print(f"judging {len(todo)} mismatches with {args.model}")
    with ThreadPoolExecutor(args.workers) as pool:
      for j in pool.map(lambda r: judge(questions[r.question_id], r), todo):
        append_judgement(out, j)
        judgements[j.question_id] = j

  result = adjudicate(records, judgements)
  ids = {r.question_id for r in records}
  labels = Counter(j.label for qid, j in judgements.items() if qid in ids)
  spent = sum(
    cost_usd(j.judge_model, j.input_tokens, j.output_tokens) or 0 for j in judgements.values()
  )
  strict = sum(r.match for r in records) / len(records)
  bird_set = sum(bool(r.match or r.set_match) for r in records) / len(records)
  print(f"run {args.run}: {result.n} tuning questions")
  print(f"strict accuracy {strict:.1%}, BIRD set accuracy {bird_set:.1%}")
  print(f"judge labels on mismatches: {dict(labels)}")
  print(
    f"adjudicated accuracy {result.accuracy:.1%} "
    "(unverified until a calibration sample is labelled)"
  )
  if result.answered_accuracy is not None:
    print(
      f"unflagged answers {result.answered}: adjudicated accuracy on answered "
      f"{result.answered_accuracy:.1%}"
    )
  print(f"judge cost so far ${spent:.2f}; judgements in {out}")

  if args.calibration:
    judged = sorted(judgements.values(), key=lambda j: j.question_id)
    sample = random.Random(20261222).sample(judged, min(args.calibration, len(judged)))
    path = REPORTS_DIR / f"{args.run}.calibration.csv"
    by_id = {r.question_id: r for r in records}
    with path.open("w", newline="", encoding="utf-8") as f:
      writer = csv.writer(f)
      writer.writerow(
        [
          "question_id",
          "db_id",
          "question",
          "evidence",
          "gold_sql",
          "agent_sql",
          "judge_label",
          "judge_reason",
          "human_label",
          "human_note",
        ]
      )
      for j in sample:
        q, r = questions[j.question_id], by_id[j.question_id]
        writer.writerow(
          [
            j.question_id,
            q.db_id,
            q.question,
            q.evidence,
            q.gold_sql,
            r.predicted_sql,
            j.label,
            j.reason,
            "",
            "",
          ]
        )
    print(f"calibration sample for hand labels: {path}")


if __name__ == "__main__":
  main()
