"""LLM judge for mismatches (plan: "execution match, plus LLM judge"), a second score beside EX.

Execution accuracy compares the agent's result with the benchmark's gold result. BIRD Mini-Dev's
gold queries contain errors (an audit published in 2026 found at least one error in 52.8% of its
examples), so a mismatch is not always the agent's fault. The judge reads each mismatch and labels
it agent_correct, both_acceptable, agent_wrong or unclear.

Adjudicated accuracy = (set matches + agent_correct + both_acceptable) / questions. A set match is
BIRD's own comparison, so only results that differ as sets are judged. It is reported
next to strict and set accuracy, never instead of them. It is only as good as the judge, so the
plan's rule applies: calibrate it against a hand-labelled sample (calibration_rows) before
trusting it. Until a person labels that sample, the dashboard marks the score unverified.

The judge model and the runner are passed in, so tests run offline.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

import sqlglot
from sqlglot import exp

from analyst.connectors.sql_runner import RunResult
from analyst.llm.baseline import load_system_prompt
from evals.runners.loader import Question
from evals.runners.records import EvalRecord

PROMPT_VERSION = "judge_v1"
LABELS = ("agent_correct", "both_acceptable", "agent_wrong", "unclear")
COUNTS_AS_RIGHT = ("agent_correct", "both_acceptable")
ROWS_SHOWN = 15
_JSON = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True)
class Judgement:
  question_id: int
  label: str
  reason: str
  judge_model: str
  prompt_version: str = PROMPT_VERSION
  input_tokens: int = 0
  output_tokens: int = 0


def tables_in(sql: str) -> set[str]:
  try:
    tree = sqlglot.parse_one(sql, read="postgres")
  except Exception:  # noqa: BLE001 - an unparsable query simply contributes no tables
    return set()
  return {t.name.lower() for t in tree.find_all(exp.Table) if t.name}


def _rows_text(result: RunResult) -> str:
  if result.rows is None:
    return f"(error: {(result.error or '')[:300]})"

  def cell(v):
    return float(v) if isinstance(v, Decimal) else v

  shown = [[cell(v) for v in row] for row in result.rows[:ROWS_SHOWN]]
  return json.dumps(
    {"columns": result.columns, "row_count": len(result.rows), "rows": shown}, default=str
  )


def build_judge_prompt(
  question: Question, pred_sql: str, gold: RunResult, pred: RunResult, schema: dict[str, str]
) -> str:
  used = sorted(tables_in(question.gold_sql) | tables_in(pred_sql))
  schema_text = "\n\n".join(schema[t] for t in used if t in schema)
  return "\n\n".join(
    [
      f"<question>{question.question}</question>",
      f"<evidence>{question.evidence}</evidence>",
      f"<schema>\n{schema_text}\n</schema>",
      f"<gold_sql>\n{question.gold_sql}\n</gold_sql>",
      f"<gold_result>\n{_rows_text(gold)}\n</gold_result>",
      f"<agent_sql>\n{pred_sql}\n</agent_sql>",
      f"<agent_result>\n{_rows_text(pred)}\n</agent_result>",
    ]
  )


def parse_judgement(text: str) -> tuple[str, str]:
  match = _JSON.search(text or "")
  if match:
    try:
      data = json.loads(match.group(0))
      label = str(data.get("label", "")).strip()
      if label in LABELS:
        return label, str(data.get("reason", "")).strip()
    except json.JSONDecodeError:
      pass
  return "unclear", "the judge reply could not be parsed"


def make_judge(client, run: Callable[[str], RunResult], schema_for: Callable[[str], dict]):
  """Return judge(question, record) -> Judgement. client.complete(system, user) is called once."""
  system = load_system_prompt(PROMPT_VERSION)

  def judge(question: Question, record: EvalRecord) -> Judgement:
    gold = run(question.gold_sql)
    pred = (
      run(record.predicted_sql)
      if record.predicted_sql.strip()
      else RunResult(None, "no SQL produced", "abstained", 0.0)
    )
    schema = schema_for(question.db_id)
    prompt = build_judge_prompt(question, record.predicted_sql, gold, pred, schema)
    completion = client.complete(system, prompt)
    label, reason = parse_judgement(completion.text)
    return Judgement(
      question.question_id,
      label,
      reason,
      completion.model,
      input_tokens=completion.input_tokens,
      output_tokens=completion.output_tokens,
    )

  return judge


def judgement_path(records_path: Path) -> Path:
  return records_path.with_name(records_path.stem + ".judged.jsonl")


def read_judgements(path: Path) -> dict[int, Judgement]:
  if not path.exists():
    return {}
  rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
  return {r["question_id"]: Judgement(**r) for r in rows}


def append_judgement(path: Path, judgement: Judgement) -> None:
  with path.open("a", encoding="utf-8") as f:
    f.write(json.dumps(asdict(judgement)) + "\n")


@dataclass(frozen=True)
class Adjudicated:
  n: int
  matched: int
  judged: int
  rescued: int  # mismatches the judge counted as right
  answered: int
  answered_right: int  # unflagged answers that matched or were rescued

  @property
  def accuracy(self) -> float:
    return (self.matched + self.rescued) / self.n if self.n else 0.0

  @property
  def answered_accuracy(self) -> float | None:
    return self.answered_right / self.answered if self.answered else None


def adjudicate(records: list[EvalRecord], judgements: dict[int, Judgement]) -> Adjudicated:
  """Combine execution match with the judge's labels. Unjudged mismatches count as wrong."""

  def right(r: EvalRecord) -> bool:
    if r.match or r.set_match:
      return True
    j = judgements.get(r.question_id)
    return j is not None and j.label in COUNTS_AS_RIGHT

  matched = sum(bool(r.match or r.set_match) for r in records)
  rescued = sum(right(r) for r in records) - matched
  unflagged = [r for r in records if r.outcome in ("", "answered")]
  return Adjudicated(
    n=len(records),
    matched=matched,
    judged=sum(1 for r in records if r.question_id in judgements),
    rescued=rescued,
    answered=len(unflagged),
    answered_right=sum(right(r) for r in unflagged),
  )
