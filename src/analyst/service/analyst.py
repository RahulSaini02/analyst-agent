"""The analyst service: what the chat UI and the API call to answer a question.

ask(db_id, question)
  1. Saved clarifications for close questions in this database become evidence, so a question
     the user already answered is not asked again (memory/store.py).
  2. The agent runs: K SQL candidates, all executed, a vote on their results (candidates.py), and
     a gate that asks a clarifying question when the agreement is below the threshold.
  3. outcome "clarify": the answer carries the question; the run is kept as pending.
     outcome "answered" or "low_confidence": the chosen SQL runs again to fetch the rows to show
     (up to MAX_ROWS), the narrator writes the answer, and the run is logged.
clarify(query_id, answer)
  Saves the user's answer and runs again with it as evidence. This run's gate flags instead of
  asking twice. It answers both kinds of question: the blocking one (status "clarify") and the
  optional one that comes with a flagged answer (status "low_confidence" with a question).
answer_anyway(query_id)
  The user skips the question: the best attempt of the first run comes back flagged.
feedback(query_id, +1 or -1, note)

Every run is written to the usage log (observability/usage.py) for the admin dashboard, and to a
trace file per run under data/app/traces for replay.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from analyst.agents.factory import (
  AGENT_CONFIGS,
  AgentApps,
  AgentConfig,
  ThreadRunner,
  build_agent_apps,
)
from analyst.agents.narrator import Narration, make_narrator, template_answer
from analyst.agents.state import AgentState, best_attempt, new_state
from analyst.guardrails.pii import load_sensitive, mask_rows, masked_columns
from analyst.guardrails.request_policy import refusal_for
from analyst.llm.client import AnthropicClient
from analyst.memory.store import ClarificationStore
from analyst.observability.pricing import cost_usd
from analyst.observability.tracing import (
  TracedClient,
  answer_turn,
  end_turn,
  init_tracing,
  record_guardrail,
  score_feedback,
)
from analyst.observability.usage import QueryLog, UsageStore
from analyst.semantic.render import SEMANTIC_LAYER_DIR

ROOT = Path(__file__).parents[3]
APP_DIR = ROOT / "data/app"
MAX_ROWS = 500  # rows returned to the UI; the row count is always the full count
AGENT_MAX_ROWS = 10_000  # rows any agent query may fetch from the database (T15.3)
DEFAULT_MODEL = "claude-opus-5-5"  # best tuning accuracy (docs/agent_v_results.md)
DEFAULT_NARRATOR_MODEL = "claude-haiku-5-5"
DEFAULT_CONFIG = "agent_vu"  # vote; flag unless all agree, with an optional question


def _json_safe(value: Any) -> Any:
  if value is None or isinstance(value, bool | int | float | str):
    return value
  if isinstance(value, Decimal):
    return float(value)
  if isinstance(value, date | datetime):
    return value.isoformat()
  return str(value)


@dataclass
class Answer:
  query_id: str
  db_id: str
  question: str
  status: str  # answered | low_confidence | clarify | abstained | failed | error
  text: str  # the narrator's answer, the clarifying question, or what went wrong
  sql: str | None = None
  columns: list[str] = field(default_factory=list)
  rows: list[list[Any]] = field(default_factory=list)
  row_count: int = 0
  truncated: bool = False
  confidence: float | None = None
  clarifying_question: str | None = None
  notes: list[str] = field(default_factory=list)
  used_clarifications: list[dict[str, str]] = field(default_factory=list)
  steps: list[dict[str, Any]] = field(default_factory=list)
  model: str = ""
  cost_usd: float | None = None
  latency_s: float = 0.0
  candidates: int | None = None
  agreement: float | None = None
  parent_id: str | None = None
  narrator_fallback: bool = False  # the template replaced a text that cited unknown numbers
  masked_columns: list[str] = field(default_factory=list)  # sensitive values hidden (T15.6)

  @property
  def flagged(self) -> bool:
    return self.status in ("low_confidence", "failed", "abstained", "error")


@dataclass
class _Pending:
  question: str
  db_id: str
  evidence: str
  state: AgentState
  session_id: str | None
  user_name: str | None
  used: list[dict[str, str]]


def available_databases(layer_dir: Path = SEMANTIC_LAYER_DIR) -> list[str]:
  """Databases with a semantic layer: the agent needs one to answer."""
  return sorted(p.name for p in layer_dir.iterdir() if p.is_dir()) if layer_dir.exists() else []


class AnalystService:
  def __init__(
    self,
    apps: AgentApps,
    narrate: Callable[..., Any],
    store: UsageStore,
    memory: ClarificationStore | None = None,
    model: str = "",
    sensitive: dict[str, set[str]] | None = None,
  ):
    self.apps = apps
    self.narrate = narrate
    self.store = store
    self.memory = memory
    self.model = model
    self.sensitive = load_sensitive() if sensitive is None else sensitive
    self._pending: dict[str, _Pending] = {}
    self._lock = threading.Lock()

  @classmethod
  def from_env(cls) -> AnalystService:
    """Build the real service. Settings come from environment variables (all optional):

    ANALYST_MODEL (claude-opus-5-5), ANALYST_NARRATOR_MODEL (claude-haiku-5-5),
    ANALYST_CONFIG (agent_vu), ANALYST_K (the config's K), ANALYST_THRESHOLD (the config's).
    """
    init_tracing()  # Langfuse traces when its keys are set (T16), before anything is built
    model = os.getenv("ANALYST_MODEL", DEFAULT_MODEL)
    config: AgentConfig = AGENT_CONFIGS[os.getenv("ANALYST_CONFIG", DEFAULT_CONFIG)]
    if os.getenv("ANALYST_K"):
      config = replace(config, k=int(os.environ["ANALYST_K"]))
    if os.getenv("ANALYST_THRESHOLD"):
      config = replace(config, threshold=float(os.environ["ANALYST_THRESHOLD"]))
    apps = build_agent_apps(
      config,
      model=model,
      db_ids=available_databases(),
      trace_dir=APP_DIR / "traces",
      runner=ThreadRunner(max_rows=AGENT_MAX_ROWS),
    )
    narrator_client = AnthropicClient(
      model=os.getenv("ANALYST_NARRATOR_MODEL", DEFAULT_NARRATOR_MODEL),
      max_tokens=1500,
      thinking={"type": "adaptive"},  # Haiku 5.5 does not accept "between_tools"
      effort="low",
    )
    return cls(
      apps,
      make_narrator(TracedClient(narrator_client, "narrate-answer")),
      UsageStore(APP_DIR / "usage.sqlite"),
      ClarificationStore(APP_DIR / "clarifications.jsonl"),
      model=model,
    )

  # ---- reading ---------------------------------------------------------------------------

  def databases(self) -> list[dict[str, Any]]:
    out = []
    for db_id, ctx in sorted(self.apps.contexts.items()):
      tables = [
        {"name": t.table, "description": t.description, "columns": len(t.columns)}
        for t in ctx.tables.values()
      ]
      out.append({"db_id": db_id, "tables": tables})
    return out

  def settings(self) -> dict[str, Any]:
    cfg = self.apps.config
    return {
      "config": cfg.name,
      "model": self.model,
      "candidates": cfg.k,
      "threshold": self.apps.threshold,
      "asks_when_unsure": cfg.ask,
      "prompt_version": self.apps.prompt_version,
    }

  # ---- asking ----------------------------------------------------------------------------

  def _saved_evidence(self, db_id: str, question: str) -> tuple[str, list[dict[str, str]]]:
    if self.memory is None:
      return "", []
    found = self.memory.relevant(db_id, question, k=2, min_similarity=0.5)
    used = [{"question": c.clarifying_question, "answer": c.answer} for c in found]
    text = "\n".join(
      f"Earlier, for a similar question: {u['question']} -> {u['answer']}" for u in used
    )
    return text, used

  def ask(
    self,
    db_id: str,
    question: str,
    *,
    session_id: str | None = None,
    user_name: str | None = None,
  ) -> Answer:
    question = " ".join(question.split())
    if db_id not in self.apps.contexts:
      raise KeyError(f"unknown database {db_id!r}")
    if not question:
      raise ValueError("the question is empty")
    refusal = refusal_for(question)
    if refusal is not None:  # never reaches the model: a data change or a secret was asked for
      answer = Answer(
        query_id=uuid.uuid4().hex[:16],
        db_id=db_id,
        question=question,
        status="abstained",
        text=refusal,
        steps=[{"node": "finish", "summary": "refused by the request policy", "latency_s": 0.0}],
      )
      with answer_turn(
        answer.query_id, question, db_id, session_id=session_id, user_id=user_name
      ) as turn:
        record_guardrail(
          "refuse-request", input={"question": question}, output={"refused": True, "reply": refusal}
        )
        self._end_turn(turn, answer)
      self._log(answer, session_id, user_name)
      return answer
    evidence, used = self._saved_evidence(db_id, question)
    return self._run(
      db_id, question, evidence, used, session_id, user_name, after_answer=False, parent=None
    )

  def clarify(self, query_id: str, answer: str) -> Answer:
    with self._lock:
      pending = self._pending.pop(query_id, None)
    if pending is None:
      raise KeyError(f"no pending clarifying question for {query_id!r}")
    answer = answer.strip()
    asked = pending.state.get("clarifying_question") or ""
    if self.memory is not None and answer:
      self.memory.add(pending.db_id, pending.question, asked, answer)
    told = f"The user was asked: {asked} They answered: {answer}"
    evidence = "\n".join(part for part in (pending.evidence, told) if part)
    out = self._run(
      pending.db_id,
      pending.question,
      evidence,
      pending.used,
      pending.session_id,
      pending.user_name,
      after_answer=True,
      parent=query_id,
      clarification=answer,
    )
    return out

  def answer_anyway(self, query_id: str) -> Answer:
    """The user skipped the clarifying question: return the first run's best attempt, flagged."""
    with self._lock:
      pending = self._pending.pop(query_id, None)
    if pending is None:
      raise KeyError(f"no pending clarifying question for {query_id!r}")
    state = dict(pending.state)
    best = best_attempt(state)
    state["outcome"] = "low_confidence" if best is not None and best.ran_clean else "failed"
    state["final_sql"] = best.sql if best is not None else None
    state["trace"] = []  # its cost was logged with the question that asked
    run_id = uuid.uuid4().hex[:16]
    with answer_turn(
      run_id,
      pending.question,
      pending.db_id,
      session_id=pending.session_id,
      user_id=pending.user_name,
      metadata={"parent_query_id": query_id, "clarification": "skipped"},
    ) as turn:
      answer = self._finish(
        state,
        pending.db_id,
        pending.question,
        pending.used,
        pending.session_id,
        pending.user_name,
        parent=query_id,
        started=time.perf_counter(),
        clarification="(skipped)",
        run_id=run_id,
      )
      self._end_turn(turn, answer)
      return answer

  def feedback(self, query_id: str, value: int, note: str = "") -> bool:
    saved = self.store.set_feedback(query_id, value, note)
    if saved:
      score_feedback(query_id, value, note)  # the score user-feedback on the turn's trace
    return saved

  # ---- internals -------------------------------------------------------------------------

  def _run(
    self,
    db_id: str,
    question: str,
    evidence: str,
    used: list[dict[str, str]],
    session_id: str | None,
    user_name: str | None,
    *,
    after_answer: bool,
    parent: str | None,
    clarification: str | None = None,
  ) -> Answer:
    started = time.perf_counter()
    run_id = uuid.uuid4().hex[:16]
    meta = {"parent_query_id": parent, "clarification": "answered" if clarification else None}
    with answer_turn(
      run_id, question, db_id, session_id=session_id, user_id=user_name, metadata=meta
    ) as turn:
      try:
        state = self.apps.run(
          new_state(question, db_id, evidence=evidence, run_id=run_id), after_answer=after_answer
        )
      except Exception as exc:  # a model or database outage must not crash the app
        answer = Answer(
          query_id=run_id,
          db_id=db_id,
          question=question,
          status="error",
          text=f"Something went wrong while answering: {type(exc).__name__}. Please try again.",
          parent_id=parent,
          latency_s=time.perf_counter() - started,
        )
        self._log(answer, session_id, user_name, error=str(exc)[:500], clarification=clarification)
        self._end_turn(turn, answer, error=f"{type(exc).__name__}: {exc}"[:500])
        return answer
      answer = self._finish(
        state,
        db_id,
        question,
        used,
        session_id,
        user_name,
        parent=parent,
        started=started,
        clarification=clarification,
        run_id=run_id,
      )
      self._end_turn(turn, answer)
      return answer

  @staticmethod
  def _end_turn(turn, answer: Answer, error: str | None = None) -> None:
    """The turn's trace output: the text the user saw, with what a reviewer filters on."""
    end_turn(
      turn,
      text=answer.text,
      status=answer.status,
      sql=answer.sql,
      confidence=answer.confidence,
      clarifying_question=answer.clarifying_question,
      row_count=answer.row_count,
      masked_columns=answer.masked_columns,
      narrator_fallback=answer.narrator_fallback,
      cost_usd=answer.cost_usd,
      latency_s=round(answer.latency_s, 3),
      error=error,
    )

  def _finish(
    self,
    state: AgentState,
    db_id: str,
    question: str,
    used: list[dict[str, str]],
    session_id: str | None,
    user_name: str | None,
    *,
    parent: str | None,
    started: float,
    clarification: str | None = None,
    run_id: str | None = None,
  ) -> Answer:
    run_id = run_id or uuid.uuid4().hex[:16]
    outcome = state.get("outcome") or "failed"
    steps, tokens, model = self._steps_and_usage(state)
    vote = next((s for s in steps if s["node"] == "candidates"), None)
    best = best_attempt(state)
    notes = list(best.verdict.issues) if best is not None and best.verdict is not None else []
    answer = Answer(
      query_id=run_id,
      db_id=db_id,
      question=question,
      status=outcome,
      text="",
      sql=state.get("final_sql"),
      confidence=state.get("confidence"),
      notes=notes,
      used_clarifications=used,
      steps=steps,
      model=model,
      parent_id=parent,
      candidates=vote["data"].get("k") if vote else None,
      agreement=vote["data"].get("share") if vote else None,
    )

    if outcome == "clarify":
      answer.clarifying_question = state.get("clarifying_question")
      answer.text = answer.clarifying_question or ""
      with self._lock:
        self._pending[run_id] = _Pending(
          question, db_id, state.get("evidence", ""), state, session_id, user_name, used
        )
    elif outcome == "abstained":
      answer.text = (
        "I could not find a reliable way to answer this from the data. Try rephrasing the "
        "question or naming the table or measure you mean."
      )
      answer.sql = None
    elif outcome in ("answered", "low_confidence") and answer.sql:
      if outcome == "low_confidence" and state.get("clarifying_question"):
        answer.clarifying_question = state.get("clarifying_question")
        with self._lock:
          self._pending[run_id] = _Pending(
            question, db_id, state.get("evidence", ""), state, session_id, user_name, used
          )
      result = self.apps.runner(answer.sql)
      if result.rows is None:
        answer.status = "failed"
        answer.text = "The query could not be run again to fetch the rows."
      else:
        answer.columns = list(result.columns or [])
        hidden = masked_columns(answer.sql, answer.columns, self.sensitive.get(db_id, set()))
        rows = mask_rows(result.rows, hidden)
        answer.masked_columns = [answer.columns[i] for i in hidden]
        if hidden:
          notes.append(
            "Values in " + ", ".join(answer.masked_columns) + " are masked as sensitive data."
          )
          record_guardrail(
            "mask-sensitive-columns",
            input={"columns": answer.columns},
            output={"masked_columns": answer.masked_columns},
          )
        answer.row_count = len(rows)
        answer.truncated = answer.row_count > MAX_ROWS or getattr(result, "truncated", False)
        answer.rows = [[_json_safe(v) for v in row] for row in rows[:MAX_ROWS]]
        try:
          narration = self.narrate(  # its model call is the narrate-answer generation
            question,
            answer.sql,
            answer.columns,
            rows,
            len(rows),
            answer.confidence if outcome == "low_confidence" else None,
            notes if outcome == "low_confidence" else None,
          )
        except Exception:  # the answer is already computed: a narrator outage must not lose it
          fallback_text = template_answer(answer.columns, rows, len(rows))
          narration = Narration(text=fallback_text, fallback=True)
        record_guardrail(
          "check-cited-numbers",
          input={"blocked_numbers": narration.blocked},
          output={"passed": not narration.fallback, "template_used": narration.fallback},
          level="WARNING" if narration.fallback else None,
          status_message="the template answer replaced the narration",  # used only with level
        )
        answer.text = narration.text
        for usage in narration.usage:
          tokens.append(usage)
        answer.steps.append(
          {
            "node": "narrate",
            "summary": "template answer (the model cited numbers not in the result)"
            if narration.fallback
            else "plain-English answer",
            "latency_s": narration.latency_s,
            "data": {"blocked_numbers": narration.blocked, "fallback": narration.fallback},
          }
        )
        answer.narrator_fallback = narration.fallback
    else:
      answer.status = "failed"
      answer.text = "I could not write a query that runs on this database for that question."

    answer.cost_usd = self._cost(tokens)
    answer.latency_s = time.perf_counter() - started
    self._log(answer, session_id, user_name, tokens=tokens, clarification=clarification)
    return answer

  @staticmethod
  def _steps_and_usage(state: AgentState) -> tuple[list[dict[str, Any]], list, str]:
    steps, tokens, model = [], [], ""
    for step in state.get("trace", []):
      steps.append(
        {
          "node": step.node,
          "summary": step.summary,
          "latency_s": round(step.latency_s, 3),
          "data": step.data,
        }
      )
      if step.usage is not None:
        tokens.append(step.usage)
        model = step.usage.model or model
    return steps, tokens, model

  @staticmethod
  def _cost(usages: list) -> float | None:
    total, known = 0.0, False
    for usage in usages:
      cost = cost_usd(
        usage.model,
        usage.input_tokens,
        usage.output_tokens,
        usage.cache_read_tokens,
        usage.cache_write_tokens,
      )
      if cost is not None:
        total, known = total + cost, True
    return round(total, 6) if known else None

  def _log(
    self,
    answer: Answer,
    session_id: str | None,
    user_name: str | None,
    *,
    tokens: list | None = None,
    error: str | None = None,
    clarification: str | None = None,
  ) -> None:
    tokens = tokens or []
    self.store.record(
      QueryLog(
        id=answer.query_id,
        db_id=answer.db_id,
        question=answer.question,
        status=answer.status,
        session_id=session_id,
        user_name=user_name,
        confidence=answer.confidence,
        sql=answer.sql,
        row_count=answer.row_count if answer.sql else None,
        answer=answer.text,
        clarifying_question=answer.clarifying_question,
        clarification=clarification,
        parent_id=answer.parent_id,
        model=answer.model or self.model,
        prompt_version=self.apps.prompt_version,
        input_tokens=sum(u.input_tokens for u in tokens),
        output_tokens=sum(u.output_tokens for u in tokens),
        cache_read_tokens=sum(u.cache_read_tokens for u in tokens),
        cache_write_tokens=sum(u.cache_write_tokens for u in tokens),
        cost_usd=answer.cost_usd,
        latency_s=round(answer.latency_s, 3),
        candidates=answer.candidates,
        agreement=answer.agreement,
        narrator_fallback=answer.narrator_fallback,
        error=error,
      )
    )
