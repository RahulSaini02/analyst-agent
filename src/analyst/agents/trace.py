"""The trace file (T11.6): every node execution of a run, saved as it happens.

One JSONL file per run, named after the run id:
  {"type": "run", ...}    the question, database and hint, written before the first step
  {"type": "step", ...}   one TraceStep per node execution, written right after the node returns
  {"type": "final", ...}  the outcome, the chosen SQL and a summary of every attempt

Writing as it goes means a crash still leaves every step that finished. traced() wraps a node so
no node needs to know about files.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from analyst.agents.state import AgentState, TraceStep


class TraceDir:
  def __init__(self, directory: Path):
    self.directory = Path(directory)
    self.directory.mkdir(parents=True, exist_ok=True)

  def path(self, run_id: str) -> Path:
    return self.directory / f"{run_id}.jsonl"

  def _append(self, run_id: str, record: dict) -> None:
    with self.path(run_id).open("a", encoding="utf-8") as f:
      f.write(json.dumps(record, default=str) + "\n")

  def start(self, state: AgentState) -> None:
    if self.path(state["run_id"]).exists():
      return
    self._append(
      state["run_id"],
      {
        "type": "run",
        "run_id": state["run_id"],
        "question": state["question"],
        "db_id": state["db_id"],
        "evidence": state.get("evidence", ""),
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
      },
    )

  def step(self, run_id: str, step: TraceStep) -> None:
    self._append(run_id, {"type": "step", **step.model_dump(mode="json")})

  def final(self, state: AgentState, update: dict) -> None:
    merged = {**state, **update}
    self._append(
      state["run_id"],
      {
        "type": "final",
        "outcome": merged.get("outcome"),
        "confidence": merged.get("confidence"),
        "final_sql": merged.get("final_sql"),
        "retries": merged.get("retries", 0),
        "attempts": [
          {
            "number": a.number,
            "sql": a.sql,
            "dry_run_ok": a.dry_run_ok,
            "error": a.dry_run_error or a.error,
            "rows": a.result.row_count if a.result else None,
            "accepted": a.verdict.accept if a.verdict else None,
          }
          for a in merged.get("attempts", [])
        ],
      },
    )


def traced(fn: Callable[[AgentState], dict], traces: TraceDir, *, last: bool = False):
  """Wrap a node: save its trace steps to the run's file. last=True also writes the final line."""

  def wrapper(state: AgentState) -> dict:
    traces.start(state)
    update = fn(state)
    for step in update.get("trace", []):
      traces.step(state["run_id"], step)
    if last:
      traces.final(state, update)
    return update

  return wrapper


def read_trace(path: Path) -> dict:
  """Read a trace file back: {'run': {...}, 'steps': [TraceStep], 'final': {...} or None}."""
  run, steps, final = {}, [], None
  for line in Path(path).read_text(encoding="utf-8").splitlines():
    record = json.loads(line)
    kind = record.pop("type")
    if kind == "run":
      run = record
    elif kind == "step":
      steps.append(TraceStep.model_validate(record))
    elif kind == "final":
      final = record
  return {"run": run, "steps": steps, "final": final}
