"""Tests for the mismatch judge and adjudicated accuracy. Fake model and database."""

from analyst.connectors.sql_runner import RunResult
from analyst.llm.client import Completion
from evals.runners.judge import (
  Judgement,
  adjudicate,
  append_judgement,
  build_judge_prompt,
  make_judge,
  parse_judgement,
  read_judgements,
  tables_in,
)
from evals.runners.loader import Question
from evals.runners.records import EvalRecord

Q = Question(
  7, "shop", "How many loans?", "loans means rows in loan", "SELECT COUNT(*) FROM loan", "simple"
)


def rec(qid, match=False, set_match=False, outcome="answered", sql="SELECT 2"):
  return EvalRecord(
    qid, "shop", "simple", sql, match, None, None, 1.0, 0, 0, outcome=outcome, set_match=set_match
  )


def test_tables_and_prompt():
  assert tables_in("SELECT * FROM loan l JOIN client c ON c.id = l.cid") == {"loan", "client"}
  assert tables_in("not sql at all (") == set()
  prompt = build_judge_prompt(
    Q,
    "SELECT COUNT(*) FROM client",
    RunResult([(3,)], None, None, 0.0, ["count"]),
    RunResult(None, "boom", "db_error", 0.0),
    {"loan": "CREATE TABLE loan (id int);", "client": "CREATE TABLE client (id int);", "x": "no"},
  )
  assert (
    "CREATE TABLE loan" in prompt
    and "CREATE TABLE client" in prompt
    and "no" not in prompt.split("<schema>")[1].split("</schema>")[0].replace("CREATE TABLE", "")
  )
  assert '"row_count": 1' in prompt and "(error: boom)" in prompt


def test_parse_judgement_accepts_json_and_rejects_garbage():
  assert parse_judgement('{"label": "agent_correct", "reason": "gold sorts wrong"}') == (
    "agent_correct",
    "gold sorts wrong",
  )
  assert parse_judgement('text {"label": "agent_wrong", "reason": "x"} more')[0] == "agent_wrong"
  assert parse_judgement('{"label": "maybe"}')[0] == "unclear"
  assert parse_judgement("no json")[0] == "unclear"


def test_make_judge_runs_both_queries_and_records_usage():
  calls = []

  def db(sql):
    calls.append(sql)
    return RunResult([(1,)], None, None, 0.0, ["n"])

  class Model:
    def complete(self, system, user, prefix=""):
      return Completion(
        '{"label": "both_acceptable", "reason": "ambiguous"}', 900, 60, 0.5, "claude-opus-5-5"
      )

  judge = make_judge(Model(), db, lambda db_id: {"loan": "CREATE TABLE loan (id int);"})
  j = judge(Q, rec(7))
  assert (
    j.label == "both_acceptable" and j.input_tokens == 900 and j.judge_model == "claude-opus-5-5"
  )
  assert calls == ["SELECT COUNT(*) FROM loan", "SELECT 2"]


def test_adjudicate_counts_set_matches_and_rescues(tmp_path):
  records = [
    rec(1, match=True),
    rec(2, set_match=True),
    rec(3),  # judged agent_correct: rescued
    rec(4),  # judged agent_wrong
    rec(5, outcome="low_confidence"),  # unjudged mismatch, flagged
  ]
  path = tmp_path / "j.jsonl"
  append_judgement(path, Judgement(3, "agent_correct", "gold wrong", "m"))
  append_judgement(path, Judgement(4, "agent_wrong", "missing filter", "m"))
  result = adjudicate(records, read_judgements(path))
  assert result.matched == 2 and result.rescued == 1 and result.judged == 2
  assert result.accuracy == 3 / 5
  assert result.answered == 4 and result.answered_accuracy == 3 / 4
  assert read_judgements(tmp_path / "missing.jsonl") == {}
