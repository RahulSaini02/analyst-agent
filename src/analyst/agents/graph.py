"""Assemble the agent graph (T11.7): plan, write SQL, dry-run, execute, [critic], finish.

    START -> plan --answer--> write_sql -> dry_run --ok--> execute --ok--> [critic] -> finish
               |                  ^           |                |               |
               +--refuse/clarify--+-----------+--retry---------+-----retry------+
                                  (at most MAX_RETRIES times)     |
                                                                  +--out of retries--> finish

The nodes are built elsewhere and passed in, so this module only wires them. Passing planner=None
starts at write_sql (no plan); passing critic=None goes from execute straight to finish. A gate
node, when given, runs after finish and decides to answer, ask or abstain (gating.py).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from langgraph.graph import END, START, StateGraph

from analyst.agents.dry_run import route_after_dry_run
from analyst.agents.execute import route_after_execute
from analyst.agents.state import AgentState, TraceStep, best_attempt, retries_left
from analyst.agents.trace import TraceDir, traced
from analyst.observability.tracing import observed_node

RECURSION_LIMIT = 60  # plan + 4 attempts x 4 nodes + finish is about 20; this leaves room


def route_after_plan(state: AgentState) -> Literal["write_sql", "finish"]:
  plan = state.get("plan")
  return "write_sql" if plan is None or plan.route == "answer" else "finish"


def route_after_critic(state: AgentState) -> Literal["finish", "write_sql"]:
  """Accepted answers finish. A rejection retries while retries remain, else finishes."""
  verdict = state["attempts"][-1].verdict
  if verdict is None or verdict.accept:
    return "finish"
  return "write_sql" if retries_left(state) > 0 else "finish"


def make_finish_node():
  """Pick the SQL to return and label the run.

  Outcomes: answered (the checker accepted, or there is no checker), low_confidence (the best
  attempt ran but the checker did not accept it), failed (no attempt ran clean). A refusal or a
  clarification set by the planner is left as it is.
  """

  def step(state: AgentState, update: dict, chosen: int | None) -> TraceStep:
    outcome = update.get("outcome") or state.get("outcome")
    return TraceStep(
      index=len(state.get("trace", [])),
      node="finish",
      summary=f"{outcome}" + (f" with attempt {chosen}" if chosen else ""),
      data={
        "outcome": outcome,
        "chosen_attempt": chosen,
        "attempts": len(state.get("attempts", [])),
        "confidence": update.get("confidence"),
      },
    )

  def finish_node(state: AgentState) -> dict:
    if state.get("outcome") in ("abstained", "clarify"):
      return {"trace": [step(state, {}, None)]}
    best = best_attempt(state)
    if best is None:
      update = {"outcome": "failed", "final_sql": None}
      return {**update, "trace": [step(state, update, None)]}
    if not best.ran_clean:
      update = {"outcome": "failed", "final_sql": best.sql}
      return {**update, "trace": [step(state, update, best.number)]}
    verdict = best.verdict
    accepted = verdict is None or verdict.accept
    update = {
      "outcome": "answered" if accepted else "low_confidence",
      "final_sql": best.sql,
      "confidence": verdict.confidence if verdict is not None else None,
    }
    return {**update, "trace": [step(state, update, best.number)]}

  return finish_node


def build_vote_graph(
  *,
  candidates: Callable[[AgentState], dict],
  finish: Callable[[AgentState], dict] | None = None,
  gate: Callable[[AgentState], dict] | None = None,
  traces: TraceDir | None = None,
  checkpointer=None,
):
  """START -> candidates -> finish [-> gate] -> END (candidates.py writes, runs and votes)."""
  finish = finish or make_finish_node()

  def wrap(fn, name, last=False):
    fn = observed_node(fn, name)  # a Langfuse observation per node (no-op until tracing is on)
    return traced(fn, traces, last=last) if traces is not None else fn

  graph = StateGraph(AgentState)
  graph.add_node("candidates", wrap(candidates, "candidates"))
  graph.add_node("finish", wrap(finish, "finish", last=gate is None))
  graph.add_edge(START, "candidates")
  graph.add_edge("candidates", "finish")
  if gate is not None:
    graph.add_node("gate", wrap(gate, "gate", last=True))
    graph.add_edge("finish", "gate")
    graph.add_edge("gate", END)
  else:
    graph.add_edge("finish", END)
  return graph.compile(checkpointer=checkpointer)


def build_graph(
  *,
  write_sql: Callable[[AgentState], dict],
  dry_run: Callable[[AgentState], dict],
  execute: Callable[[AgentState], dict],
  planner: Callable[[AgentState], dict] | None = None,
  critic: Callable[[AgentState], dict] | None = None,
  finish: Callable[[AgentState], dict] | None = None,
  gate: Callable[[AgentState], dict] | None = None,
  traces: TraceDir | None = None,
  checkpointer=None,
):
  """Compile the graph. With traces set, every node writes its steps to the run's trace file."""
  finish = finish or make_finish_node()

  def wrap(fn, name, last=False):
    fn = observed_node(fn, name)  # a Langfuse observation per node (no-op until tracing is on)
    return traced(fn, traces, last=last) if traces is not None else fn

  graph = StateGraph(AgentState)
  if planner is not None:
    graph.add_node("plan", wrap(planner, "plan"))
  graph.add_node("write_sql", wrap(write_sql, "write_sql"))
  graph.add_node("dry_run", wrap(dry_run, "dry_run"))
  graph.add_node("execute", wrap(execute, "execute"))
  if critic is not None:
    graph.add_node("critic", wrap(critic, "critic"))
  graph.add_node("finish", wrap(finish, "finish", last=gate is None))
  if gate is not None:
    graph.add_node("gate", wrap(gate, "gate", last=True))

  if planner is not None:
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", route_after_plan)
  else:
    graph.add_edge(START, "write_sql")
  graph.add_edge("write_sql", "dry_run")
  graph.add_conditional_edges("dry_run", route_after_dry_run)
  after_ok = "critic" if critic is not None else "finish"
  graph.add_conditional_edges(
    "execute",
    route_after_execute,
    {"ok": after_ok, "retry": "write_sql", "finish": "finish"},
  )
  if critic is not None:
    graph.add_conditional_edges("critic", route_after_critic)
  if gate is not None:
    graph.add_edge("finish", "gate")
    graph.add_edge("gate", END)
  else:
    graph.add_edge("finish", END)
  return graph.compile(checkpointer=checkpointer)
