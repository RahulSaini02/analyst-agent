"""Confidence gating (T13.2): after a run, answer, ask or abstain.

The critic's confidence says how likely the result answers the question. A run with confidence at
or above the threshold is answered. Below it, what happens depends on the mode of the gate:
  ask      write one clarifying question and end the run with outcome "clarify" (the caller gets
           the user's answer and runs again with it as evidence)
  abstain  return no answer
  flag     return the answer but mark it low_confidence, so the caller can show a warning
  flag_ask return the answer marked low_confidence and also write one clarifying question; the
           user may answer it to refine the answer, but is not blocked (the deployed agent)

So an answer is "silent" only when it is returned unflagged: outcome "answered".
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from analyst.agents.state import AgentState, TraceStep

Action = Literal["answer", "ask", "abstain"]
LowMode = Literal["ask", "abstain", "flag", "flag_ask"]
CONFIG_PATH = Path(__file__).parents[3] / "evals/config/thresholds.json"


@dataclass(frozen=True)
class Gate:
  threshold: float  # confidence needed to answer without a flag
  on_low: LowMode


def load_threshold(path: Path = CONFIG_PATH, default: float = 0.7) -> float:
  """The answer threshold chosen on the tuning data and saved in a config file."""
  if not path.exists():
    return default
  return float(json.loads(path.read_text(encoding="utf-8"))["answer_threshold"])


def decide(state: AgentState, gate: Gate) -> tuple[Action, str]:
  """Return (action, reason). Only runs that produced an answer or failed are gated."""
  outcome = state.get("outcome")
  confidence = state.get("confidence")
  if outcome in ("abstained", "clarify"):
    return "answer", "already decided"  # nothing to gate: the planner refused or asked
  if outcome == "failed":
    confidence = 0.0  # no attempt ran clean: the agent has no answer to be confident in
  if confidence is None:
    return "answer", "no confidence available"
  if confidence >= gate.threshold and outcome == "answered":
    return "answer", f"confidence {confidence:.2f} meets {gate.threshold:.2f}"
  reason = f"confidence {confidence:.2f} is below {gate.threshold:.2f}"
  if gate.on_low == "ask":
    return "ask", reason
  if gate.on_low == "abstain":
    return "abstain", reason
  return "answer", reason + " (flagged)"


def make_gate_node(gate: Gate, clarify: Callable[[AgentState], dict] | None = None):
  """Build the node that runs after finish and applies the gate."""
  if gate.on_low in ("ask", "flag_ask") and clarify is None:
    raise ValueError("a gate that asks needs a clarify node")

  def step(state: AgentState, summary: str, data: dict) -> TraceStep:
    return TraceStep(
      index=len(state.get("trace", [])),
      node="finish",
      summary=summary,
      data={"gate": True, "threshold": gate.threshold, "mode": gate.on_low, **data},
    )

  def gate_node(state: AgentState) -> dict:
    action, reason = decide(state, gate)
    data = {"action": action, "confidence": state.get("confidence"), "reason": reason}
    if action == "ask":
      update = clarify(state)  # type: ignore[misc]
      update["trace"] = [step(state, f"ask: {reason}", data), *update.get("trace", [])]
      return update
    if action == "abstain":
      return {"outcome": "abstained", "trace": [step(state, f"abstain: {reason}", data)]}
    flagged = (
      state.get("outcome") == "answered" and (state.get("confidence") or 1.0) < gate.threshold
    )
    update: dict = {}
    low = flagged or state.get("outcome") == "low_confidence"
    if gate.on_low in ("flag", "flag_ask") and low:
      update["outcome"] = "low_confidence"
    update["trace"] = [step(state, f"answer: {reason}", data)]
    if gate.on_low == "flag_ask" and low:
      # Keep the flagged answer and add an optional question (clarify sets outcome "clarify" or
      # "abstained"; only its question and trace are kept here).
      asked = clarify(state)  # type: ignore[misc]
      update["clarifying_question"] = asked.get("clarifying_question")
      update["trace"] += asked.get("trace", [])
    return update

  return gate_node
