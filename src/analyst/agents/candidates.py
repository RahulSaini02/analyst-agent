"""Self-consistency by execution: write K SQL candidates, run them all, vote on their results.

Why: one sample from the writer is right or wrong with no warning. Independent samples that return
the same result are right much more often than a single sample, and the share of samples that
agree is a confidence signal that needs no extra model call (see docs/agent_v_results.md).

Flow, inside one node:
1. Write K candidates from the same cached prompt. They differ because sampling is random.
2. Check each one with the SELECT-only guard, then run it. A candidate that fails gets one repair
   call that shows it the error.
3. Group the candidates whose results are equal as sets of rows (the BIRD comparison). Numbers are
   rounded to 6 significant digits first, so float noise does not split a group.
4. The biggest group wins. Non-empty results beat empty ones; ties go to fewer columns, then to
   the earliest candidate.
5. confidence = winners / K. Failed candidates count against it.

Model calls run in a thread pool; every database call stays on the calling thread, so a caller
with one connection per thread (ThreadRunner) is safe. The winner is marked with a verdict of
source "vote", so the finish node and the confidence gate work unchanged.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal

from analyst.agents.checks import run_checks
from analyst.agents.sql_node import build_prompt, schema_and_layer
from analyst.agents.state import (
  AgentState,
  Attempt,
  CriticVerdict,
  TraceStep,
  Usage,
  summarize_rows,
)
from analyst.agents.tools import ToolContext
from analyst.connectors.sql_runner import RunResult
from analyst.guardrails.sql_policy import check_select_only
from analyst.llm.baseline import extract_sql, load_system_prompt

PROMPT_VERSION = "sql_writer_v2"
DEFAULT_K = 5
ERROR_CHARS = 600
CACHE_WARM_S = 240  # the prompt cache lives 5 minutes; after 4 without a call, assume it is cold


def _norm_value(value: object) -> object:
  if value is None or isinstance(value, bool):
    return value
  if isinstance(value, int | float | Decimal):
    number = float(value)
    if math.isnan(number):
      return "NaN"
    return float(f"{number:.6g}")
  return value if isinstance(value, str) else str(value)


def result_key(rows: list[tuple]) -> frozenset:
  """A hashable form of a result, equal for results that match as sets of rows."""
  return frozenset(tuple(_norm_value(v) for v in row) for row in rows)


@dataclass
class Candidate:
  number: int
  sql: str
  rows: list[tuple] | None = None
  columns: list[str] = field(default_factory=list)
  error: str | None = None
  error_type: str | None = None
  repaired: bool = False

  @property
  def ok(self) -> bool:
    return self.rows is not None and self.error is None

  def attempt(self, verdict: CriticVerdict | None = None) -> Attempt:
    return Attempt(
      number=self.number,
      sql=self.sql,
      dry_run_ok=self.error_type not in ("not_select",),
      dry_run_error=self.error if self.error_type == "not_select" else None,
      executed=self.error_type != "not_select",
      error=self.error,
      error_type=self.error_type,
      result=summarize_rows(self.rows, self.columns) if self.rows is not None else None,
      verdict=verdict,
    )


@dataclass(frozen=True)
class Vote:
  winner: int | None  # candidate number, None when no candidate ran
  share: float  # winners / K
  groups: list[list[int]]  # candidate numbers per distinct result, biggest first
  empty_winner: bool


def vote(candidates: list[Candidate], k: int) -> Vote:
  """Group candidates by result and pick the winning group."""
  groups: dict[frozenset, list[Candidate]] = {}
  for cand in candidates:
    if cand.ok:
      groups.setdefault(result_key(cand.rows or []), []).append(cand)
  if not groups:
    return Vote(None, 0.0, [], False)

  def rank(item: tuple[frozenset, list[Candidate]]) -> tuple:
    key, members = item
    width = len(members[0].columns) or (len(next(iter(key))) if key else 0)
    return (bool(key), len(members), -width, -min(c.number for c in members))

  ordered = sorted(groups.items(), key=rank, reverse=True)
  key, members = ordered[0]
  return Vote(
    winner=min(c.number for c in members),
    share=len(members) / k,
    groups=[[c.number for c in m] for _, m in ordered],
    empty_winner=not key,
  )


def make_candidates_node(
  client,
  context_for: Callable[[str], ToolContext],
  run: Callable[[str], RunResult],
  *,
  k: int = DEFAULT_K,
  prompt_version: str = PROMPT_VERSION,
  max_parallel: int = 8,
  repair: bool = True,
):
  """Build the node. client.complete(system, user, prefix=...) is called K times per question."""
  if k < 1:
    raise ValueError("k must be at least 1")
  system = load_system_prompt(prompt_version)
  prompts: dict[str, tuple[str, str]] = {}
  pool = ThreadPoolExecutor(max_workers=max(1, max_parallel))
  last_call: dict[str, float] = {}  # db_id -> time of the last call that used its cached prefix

  def write(prefix: str, tails: list[str], db_id: str = "") -> list:
    """One completion per tail. With a cold cache, one call goes first and writes the cache, so
    the parallel calls after it read the prefix instead of each writing it again."""
    call = lambda tail: client.complete(system, tail, prefix=prefix)  # noqa: E731
    first: list = []
    if len(tails) > 1 and time.monotonic() - last_call.get(db_id, -1e9) > CACHE_WARM_S:
      first, tails = [call(tails[0])], tails[1:]
    last_call[db_id] = time.monotonic()
    return first + list(pool.map(call, tails))

  def execute(cand: Candidate) -> None:
    blocked = check_select_only(cand.sql)
    if blocked is not None:
      cand.rows, cand.error, cand.error_type = None, blocked, "not_select"
      return
    result = run(cand.sql)
    if result.rows is None:
      cand.rows = None
      cand.error = (result.error or "The query failed.")[:ERROR_CHARS]
      cand.error_type = result.error_type or "db_error"
    else:
      cand.rows, cand.columns, cand.error, cand.error_type = (
        result.rows,
        list(result.columns or []),
        None,
        None,
      )

  def candidates_node(state: AgentState) -> dict:
    start = time.perf_counter()
    ctx = context_for(state["db_id"])
    if state["db_id"] not in prompts:
      prompts[state["db_id"]] = schema_and_layer(ctx)
    schema, layer = prompts[state["db_id"]]
    prefix, tail, focus = build_prompt(ctx, state, schema, layer)

    completions = write(prefix, [tail] * k, state["db_id"])
    cands = [Candidate(i + 1, extract_sql(c.text)) for i, c in enumerate(completions)]
    by_sql: dict[str, Candidate] = {}
    for cand in cands:  # run each distinct query once
      seen = by_sql.get(cand.sql)
      if seen is None:
        execute(cand)
        by_sql[cand.sql] = cand
      else:
        cand.rows, cand.columns = seen.rows, seen.columns
        cand.error, cand.error_type = seen.error, seen.error_type

    failed = [c for c in cands if not c.ok]
    if repair and failed:
      tails = []
      for cand in failed:
        retry_state = {**state, "attempts": [cand.attempt()], "feedback": ""}
        tails.append(build_prompt(ctx, retry_state, schema, layer)[1])
      fixes = write(prefix, tails, state["db_id"])
      completions += fixes
      for cand, fix in zip(failed, fixes, strict=True):
        cand.sql, cand.repaired = extract_sql(fix.text), True
        execute(cand)

    result = vote(cands, k)
    by_number = {c.number: c for c in cands}
    attempts = []
    for cand in cands:
      verdict = None
      if cand.number == result.winner:
        winner_attempt = cand.attempt()
        issues = run_checks(state["question"], winner_attempt)
        rejected = [i for i in issues if i.severity == "reject"]
        confidence = result.share * (0.5 if rejected else 1.0)
        notes = [i.message for i in issues]
        # Disagreeing candidates show where the question is ambiguous; the clarify node reads
        # these notes to ask about that exact point.
        for group in result.groups[1:3]:
          other = by_number[group[0]]
          notes.append(
            f"{len(group)} of {k} candidates read the question differently and got another "
            f"result: {' '.join(other.sql.split())[:400]}"
          )
        verdict = CriticVerdict(
          accept=not rejected,
          source="vote",
          issues=notes,
          feedback="",
          confidence=round(confidence, 4),
        )
      attempts.append(cand.attempt(verdict))

    usage = Usage(
      model=completions[0].model if completions else "",
      input_tokens=sum(c.input_tokens for c in completions),
      output_tokens=sum(c.output_tokens for c in completions),
      cache_read_tokens=sum(getattr(c, "cache_read_tokens", 0) for c in completions),
      cache_write_tokens=sum(getattr(c, "cache_write_tokens", 0) for c in completions),
    )
    summary = (
      f"{k} candidates, {len(result.groups)} distinct results, winner {result.winner} "
      f"with {result.share:.0%}"
      if result.winner is not None
      else f"{k} candidates, none ran"
    )
    step = TraceStep(
      index=len(state.get("trace", [])),
      node="candidates",
      summary=summary,
      usage=usage,
      latency_s=time.perf_counter() - start,
      data={
        "k": k,
        "prompt_version": prompt_version,
        "focus": focus,
        "winner": result.winner,
        "share": result.share,
        "groups": result.groups,
        "empty_winner": result.empty_winner,
        "candidates": [
          {
            "number": c.number,
            "sql": c.sql,
            "ok": c.ok,
            "error_type": c.error_type,
            "rows": len(c.rows) if c.rows is not None else None,
            "repaired": c.repaired,
          }
          for c in cands
        ],
      },
    )
    return {"attempts": attempts, "retries": len(failed), "trace": [step]}

  return candidates_node
