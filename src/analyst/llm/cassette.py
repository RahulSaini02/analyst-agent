"""Record and replay the model and database calls of one run (T11.6).

ADR 0001: resuming from a checkpoint runs later steps again, and model calls may differ. Exact
replay needs the recorded responses. RecordingClient and RecordingRunner write every call to one
JSONL cassette; ReplayClient and ReplayRunner serve them back in order, so the same graph run
offline gives the same trace.

Each entry stores a fingerprint of the request. On replay a different request (a changed prompt,
a different order) raises ReplayMismatch instead of silently returning the wrong answer.
This is for one run at a time: use a cassette per question, not one shared by parallel runs.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from analyst.connectors.sql_runner import RunResult
from analyst.llm.client import Completion, ModelTurn, ToolUse


class ReplayMismatch(Exception):
  """The replayed run asked for something the recording does not hold."""


def fingerprint(*parts) -> str:
  text = json.dumps(parts, sort_keys=True, default=str)
  return hashlib.sha256(text.encode()).hexdigest()[:16]


class Cassette:
  def __init__(self, path: Path):
    self.path = Path(path)

  def append(self, entry: dict) -> None:
    self.path.parent.mkdir(parents=True, exist_ok=True)
    with self.path.open("a", encoding="utf-8") as f:
      f.write(json.dumps(entry, default=str) + "\n")

  def entries(self) -> list[dict]:
    if not self.path.exists():
      return []
    return [json.loads(line) for line in self.path.read_text("utf-8").splitlines() if line]


class RecordingClient:
  """Wraps a model client and records every call."""

  def __init__(self, inner, cassette: Cassette):
    self.inner, self.cassette = inner, cassette

  def complete(self, system, user, prefix=""):
    result = self.inner.complete(system, user, prefix=prefix)
    self.cassette.append(
      {
        "kind": "complete",
        "request": fingerprint(system, user, prefix),
        "response": asdict(result),
      }
    )
    return result

  def converse(self, system, messages, tools, tool_choice=None):
    turn = self.inner.converse(system, messages, tools, tool_choice=tool_choice)
    self.cassette.append(
      {
        "kind": "converse",
        "request": fingerprint(system, messages, tools, tool_choice),
        "response": asdict(turn),
      }
    )
    return turn


class RecordingRunner:
  """Wraps a SQL runner (sql -> RunResult) and records every call."""

  def __init__(self, inner, cassette: Cassette):
    self.inner, self.cassette = inner, cassette

  def __call__(self, sql: str) -> RunResult:
    result = self.inner(sql)
    self.cassette.append({"kind": "sql", "request": fingerprint(sql), "response": asdict(result)})
    return result


class _Replay:
  def __init__(self, cassette: Cassette):
    self.queue = cassette.entries()
    self.position = 0

  def next(self, kind: str, request: str) -> dict:
    if self.position >= len(self.queue):
      raise ReplayMismatch(f"the recording has no more calls, but a {kind} call was made")
    entry = self.queue[self.position]
    if entry["kind"] != kind or entry["request"] != request:
      raise ReplayMismatch(
        f"call {self.position + 1}: expected a recorded {entry['kind']} call with request "
        f"{entry['request']}, got {kind} with {request}"
      )
    self.position += 1
    return entry["response"]


class ReplayClient(_Replay):
  def complete(self, system, user, prefix=""):
    return Completion(**self.next("complete", fingerprint(system, user, prefix)))

  def converse(self, system, messages, tools, tool_choice=None):
    data = self.next("converse", fingerprint(system, messages, tools, tool_choice))
    data["tool_uses"] = [ToolUse(**u) for u in data["tool_uses"]]
    return ModelTurn(**data)


class ReplayRunner(_Replay):
  def __call__(self, sql: str) -> RunResult:
    data = self.next("sql", fingerprint(sql))
    data["rows"] = None if data["rows"] is None else [tuple(r) for r in data["rows"]]
    return RunResult(**data)
