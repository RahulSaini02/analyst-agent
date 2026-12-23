"""State of one agent run (T11.1): question, plan, SQL attempts, result, critic verdict, trace.

LangGraph passes one state object between the nodes. A node returns only the keys it changes.
Two keys use reducers, so a node can add to them instead of replacing them:
  trace    every node appends its TraceStep (plain list addition)
  attempts a node adds an Attempt, or sends back one with an existing number to update it

Everything here is JSON-safe. That keeps the trace file readable, lets a checkpointer save the
state, and lets a test rebuild a run from the saved steps.
"""

from __future__ import annotations

import operator
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict

MAX_RETRIES = 3  # the critic may send the SQL writer back this many times
SAMPLE_ROWS = 20  # rows of a result kept in the state for the critic and the trace
PREVIEW_CHARS = 500  # longest tool result text kept in a trace step

Node = Literal[
  "plan", "write_sql", "dry_run", "execute", "critic", "finish", "candidates", "narrate"
]
Route = Literal["answer", "clarify", "refuse"]
Outcome = Literal["answered", "low_confidence", "clarify", "abstained", "failed"]
Judge = Literal["rules", "llm", "vote"]


class Record(BaseModel):
  """Base for every record: frozen, so a node builds a new one instead of editing in place."""

  model_config = ConfigDict(extra="forbid", frozen=True)


class Usage(Record):
  """Tokens of one model call. input_tokens is the total, cache_* are parts of it."""

  model: str = ""
  input_tokens: int = 0
  output_tokens: int = 0
  cache_read_tokens: int = 0
  cache_write_tokens: int = 0


class ToolCall(Record):
  """One tool the planner called (schema, layer and so on), kept for the trace."""

  name: str
  arguments: dict[str, Any] = {}
  result_preview: str = ""
  error: str | None = None
  latency_s: float = 0.0


class Plan(Record):
  """What the planner decided. route says whether to answer, ask the user, or refuse."""

  route: Route = "answer"
  tables: list[str] = []
  approach: str = ""
  clarifying_question: str | None = None
  refusal_reason: str | None = None


class ResultSummary(Record):
  """A query result cut down to what the critic and the trace need."""

  row_count: int
  columns: list[str] = []
  sample_rows: list[list[Any]] = []
  null_counts: list[int] = []  # per column, over all rows
  truncated: bool = False  # True when sample_rows holds fewer rows than row_count
  duplicate_rows: int = 0  # rows minus distinct rows, over the whole result (a join fan-out sign)


class CriticVerdict(Record):
  accept: bool
  source: Judge
  issues: list[str] = []
  feedback: str = ""  # what the SQL writer should change; empty when accepted
  confidence: float | None = None  # 0 to 1, set from T13


class Attempt(Record):
  """One SQL candidate and everything learned about it."""

  number: int  # 1 for the first try
  sql: str
  dry_run_ok: bool | None = None  # None until the EXPLAIN node has run
  dry_run_error: str | None = None
  estimated_cost: float | None = None  # the planner's total cost estimate from EXPLAIN
  estimated_rows: int | None = None  # and its estimate of the rows returned
  executed: bool = False
  error: str | None = None
  error_type: str | None = None
  result: ResultSummary | None = None
  verdict: CriticVerdict | None = None

  @property
  def ran_clean(self) -> bool:
    return self.executed and self.error is None and self.result is not None


class TraceStep(Record):
  """One node execution. data holds node-specific JSON-safe details for replay."""

  index: int
  node: Node
  summary: str
  usage: Usage | None = None
  tool_calls: list[ToolCall] = []
  latency_s: float = 0.0
  error: str | None = None
  data: dict[str, Any] = {}


def merge_attempts(old: list[Attempt], new: list[Attempt]) -> list[Attempt]:
  """Reducer: an attempt with a number already present replaces it, others are appended."""
  merged = list(old)
  for attempt in new:
    for position, existing in enumerate(merged):
      if existing.number == attempt.number:
        merged[position] = attempt
        break
    else:
      merged.append(attempt)
  return merged


class AgentState(TypedDict, total=False):
  run_id: str
  question: str
  db_id: str
  evidence: str  # the BIRD hint, set only in conditions that answer clarifying questions
  plan: Plan | None
  attempts: Annotated[list[Attempt], merge_attempts]
  feedback: str  # critic or EXPLAIN feedback for the next SQL attempt
  retries: int  # how many times the SQL writer was sent back
  outcome: Outcome | None
  confidence: float | None
  clarifying_question: str | None  # set when the run ends asking the user something
  final_sql: str | None
  trace: Annotated[list[TraceStep], operator.add]


def new_state(
  question: str, db_id: str, evidence: str = "", run_id: str | None = None
) -> AgentState:
  """The state a run starts with. Pass run_id to make a test deterministic."""
  return AgentState(
    run_id=run_id or uuid.uuid4().hex,
    question=question,
    db_id=db_id,
    evidence=evidence,
    plan=None,
    attempts=[],
    feedback="",
    retries=0,
    outcome=None,
    confidence=None,
    clarifying_question=None,
    final_sql=None,
    trace=[],
  )


def retries_left(state: AgentState) -> int:
  return max(0, MAX_RETRIES - state.get("retries", 0))


def next_attempt_number(state: AgentState) -> int:
  return len(state.get("attempts", [])) + 1


def best_attempt(state: AgentState) -> Attempt | None:
  """The attempt to return when the retries run out.

  Preference: an accepted attempt, then the latest one that ran clean, then the latest one.
  """
  attempts = state.get("attempts", [])
  for attempt in reversed(attempts):
    if attempt.verdict is not None and attempt.verdict.accept and attempt.ran_clean:
      return attempt
  for attempt in reversed(attempts):
    if attempt.ran_clean:
      return attempt
  return attempts[-1] if attempts else None


def _json_safe(value: Any) -> Any:
  if value is None or isinstance(value, (bool, int, float, str)):
    return value
  if isinstance(value, Decimal):
    return str(value)  # a float would lose exactness
  if isinstance(value, (date, datetime)):
    return value.isoformat()
  return str(value)


def summarize_rows(rows: list[tuple], columns: list[str] | None = None) -> ResultSummary:
  """Cut a result to SAMPLE_ROWS rows, make the values JSON-safe and count NULLs per column."""
  width = len(columns) if columns else (len(rows[0]) if rows else 0)
  null_counts = [0] * width
  distinct = set()
  for row in rows:
    distinct.add(tuple(_json_safe(v) for v in row))
    for position, value in enumerate(row[:width]):
      if value is None:
        null_counts[position] += 1
  return ResultSummary(
    row_count=len(rows),
    columns=list(columns or []),
    sample_rows=[[_json_safe(v) for v in row] for row in rows[:SAMPLE_ROWS]],
    null_counts=null_counts,
    truncated=len(rows) > SAMPLE_ROWS,
    duplicate_rows=len(rows) - len(distinct),
  )
