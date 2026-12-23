"""Build an agent condition into a predictor the eval harness can call (T11.7).

An AgentConfig is data, like the single-call Condition: which nodes are switched on and whether
the run sees the evidence hint. build_agent_predictor wires clients, tool contexts, a database
runner per thread, the graph and the trace directory, and returns predict(question) -> Prediction.

The graph runs inside predict, so the harness stays unchanged. Parallel runs are safe: each run
has its own state and trace file, and each thread has its own database connection.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from analyst.agents.candidates import make_candidates_node
from analyst.agents.clarify import make_clarify_node
from analyst.agents.critic import make_critic_node
from analyst.agents.dry_run import make_dry_run_node
from analyst.agents.execute import make_execute_node
from analyst.agents.gating import Gate, load_threshold, make_gate_node
from analyst.agents.graph import RECURSION_LIMIT, build_graph, build_vote_graph
from analyst.agents.planner import make_planner_node
from analyst.agents.sql_node import make_sql_node
from analyst.agents.state import AgentState, new_state
from analyst.agents.tools import ToolContext
from analyst.agents.trace import TraceDir, read_trace
from analyst.connectors.sql_runner import connect_readonly, run_sql
from analyst.llm.client import AnthropicClient
from analyst.llm.response_cache import CachedClient
from analyst.llm.types import Prediction
from analyst.observability.tracing import TracedClient, TracedRunner, agent_output, agent_run

TIMEOUT_MS = 60_000


@dataclass(frozen=True)
class AgentConfig:
  name: str
  use_planner: bool = True
  planner_prompt: str = "planner_v1"
  keep_approach: bool = True  # False: the writer gets the planner's tables but not its advice
  critic: bool = False
  use_evidence: bool = False  # send the BIRD hint with the question (ablations only)
  ask: bool = False  # E: low confidence ends the run asking a question; the oracle answers it
  threshold: float | None = None  # answer threshold for the gate; None reads the config file
  k: int = 0  # above 0: write k candidates and vote on their results (candidates.py), no loop
  writer_prompt: str = "sql_writer_v1"
  writer_effort: str = "medium"
  thinking: str = "adaptive"  # "adaptive", or "between_tools" for no thinking (far fewer tokens)
  # Vote agents only (k > 0) that do not ask: "flag" marks low agreement; "flag_ask" also writes an
  # optional clarifying question the user may answer to refine the flagged answer.
  gate_mode: str = "flag"


AGENT_CONFIGS: dict[str, AgentConfig] = {
  "agent_t11": AgentConfig("agent_t11"),
  # Ablation: the same writer, dry run and execute, but no planner. Compared with agent_t11 it
  # isolates the planner; compared with baseline_c it isolates the writer prompt and the loop.
  "agent_noplan": AgentConfig("agent_noplan", use_planner=False),
  # Planner ablations. agent_tables keeps only the planner's table choice (v1 prompt);
  # agent_p2 uses the tighter planner_v2 prompt and keeps its approach.
  "agent_tables": AgentConfig("agent_tables", keep_approach=False),
  "agent_p2": AgentConfig("agent_p2", planner_prompt="planner_v2"),
  # D: the loop with the critic. The planner keeps only its table choice (agent_tables), because
  # its approach text lowered accuracy by 6 points in agent_t11.
  "agent_d": AgentConfig("agent_d", critic=True, keep_approach=False),
  # D without the planner: the writer with the whole schema and layer, then the critic.
  "agent_d_noplan": AgentConfig("agent_d_noplan", use_planner=False, critic=True),
  # D with the evidence hint for every question. Not a deployable condition: it gives the answer
  # an asked question would get, so E at any threshold can be computed from D and this run.
  "agent_d_hint": AgentConfig("agent_d_hint", use_planner=False, critic=True, use_evidence=True),
  # E: D plus clarification. A run that ends below the confidence threshold asks one question,
  # the evaluation answers it with the BIRD evidence hint, and the question is run again.
  # The planner is left out: it added no accuracy in the T11 ablations and cost 3 times more.
  "agent_e": AgentConfig("agent_e", use_planner=False, critic=True, ask=True),
  # V: self-consistency. Five candidates from the v2 writer prompt, all run, the biggest group of
  # equal results wins and its share is the confidence. No planner, no LLM critic.
  "agent_v1": AgentConfig(
    "agent_v1", use_planner=False, k=1, writer_prompt="sql_writer_v2", threshold=1.0
  ),
  "agent_v": AgentConfig(
    "agent_v", use_planner=False, k=5, writer_prompt="sql_writer_v2", threshold=0.8
  ),
  # V with the hint on every question (ablation, like agent_d_hint): the upper bound for F.
  "agent_v_hint": AgentConfig(
    "agent_v_hint",
    use_planner=False,
    k=5,
    writer_prompt="sql_writer_v2",
    use_evidence=True,
    threshold=0.8,
  ),
  # F: V plus clarification. Below the agreement threshold it asks one question first; the
  # evaluation answers with the evidence hint and the vote runs again. Threshold 1.0 (ask unless
  # all 5 agree) from the sweep in evals/reports/agent_f_sweep__sonnet55.md. It helped Sonnet
  # (+5 points over V) but not Opus, whose layer-only answers were already as good as hinted ones.
  "agent_f": AgentConfig(
    "agent_f", use_planner=False, k=5, writer_prompt="sql_writer_v2", ask=True, threshold=1.0
  ),
  # VU, the deployed agent: 5 candidates and a vote; the answer is unflagged only when all 5 agree,
  # otherwise it comes back flagged with an optional clarifying question. Chosen on the tuning
  # split (docs/agent_v_results.md): with Opus 5.5, unanimous answers cover about 91% of questions
  # and are about 87% right by BIRD's set comparison; asking first (agent_f) added no accuracy.
  "agent_vu": AgentConfig(
    "agent_vu",
    use_planner=False,
    k=5,
    writer_prompt="sql_writer_v2",
    threshold=1.0,
    gate_mode="flag_ask",
  ),
}


class ThreadRunner:
  """A SQL runner with one read-only connection per thread (psycopg connections are not shared).

  max_rows caps what one query may fetch (the app sets it; evals leave it off so results compare
  in full against the gold result).
  """

  def __init__(self, timeout_ms: int = TIMEOUT_MS, max_rows: int | None = None):
    self.timeout_ms = timeout_ms
    self.max_rows = max_rows
    self._local = threading.local()

  def __call__(self, sql: str):
    conn = getattr(self._local, "conn", None)
    if conn is None or conn.closed:
      conn = self._local.conn = connect_readonly()
    return run_sql(conn, sql, timeout_ms=self.timeout_ms, max_rows=self.max_rows)


def summarize_run(final: AgentState) -> dict:
  """Token, latency and retry totals of a finished run, from its trace."""
  total = {"input": 0, "output": 0, "read": 0, "write": 0, "latency": 0.0, "model": ""}
  for step in final.get("trace", []):
    total["latency"] += step.latency_s if step.usage is not None else 0.0
    if step.usage is not None:
      total["input"] += step.usage.input_tokens
      total["output"] += step.usage.output_tokens
      total["read"] += step.usage.cache_read_tokens
      total["write"] += step.usage.cache_write_tokens
      total["model"] = step.usage.model or total["model"]
  return total


def prediction_from_state(
  final: AgentState, prompt_version: str, earlier: AgentState | None = None, clarified: bool = False
) -> Prediction:
  """Build the Prediction. earlier is a first run whose cost is added to this one."""
  counted = {**final, "trace": (earlier or {}).get("trace", []) + final.get("trace", [])}
  total = summarize_run(counted)
  outcome = final.get("outcome") or ""
  no_answer = outcome in ("abstained", "clarify")  # nothing to run, whatever SQL was drafted
  return Prediction(
    sql="" if no_answer else final.get("final_sql") or "",
    model_latency_s=total["latency"],
    input_tokens=total["input"],
    output_tokens=total["output"],
    prompt_version=prompt_version,
    model=total["model"],
    cache_read_tokens=total["read"],
    cache_write_tokens=total["write"],
    outcome=final.get("outcome") or "",
    confidence=final.get("confidence"),
    retries=final.get("retries", 0),
    clarified=clarified,
  )


def base_prompt_version(config: AgentConfig) -> str:
  """The prompt label recorded with every prediction (the threshold is added when it applies)."""
  version = f"{config.name}+cache"
  if config.writer_prompt != "sql_writer_v1":
    version = f"{config.name}+{config.writer_prompt}+cache"
  if config.k > 0:
    version += f"+k{config.k}"
  return version


def gate_threshold(config: AgentConfig) -> float | None:
  """The confidence threshold the condition's gate uses, or None when it has no gate."""
  if not (config.ask or config.k > 0):
    return None
  return config.threshold if config.threshold is not None else load_threshold()


def prediction_from_trace(trace_dir: Path, run_id: str, config: AgentConfig) -> Prediction | None:
  """Rebuild a finished run's Prediction from its trace file; None when it is not complete.

  Lets an interrupted eval resume without paying for finished questions again. A trace counts
  only when it has a final line and its writer prompt matches the config, so a trace left by an
  older prompt is never reused. A run that asked a question also needs its second run (-r2).
  """
  path = Path(trace_dir) / f"{run_id}.jsonl"
  if not path.exists():
    return None
  first = read_trace(path)
  if first["final"] is None:
    return None
  writers = {
    s.data.get("prompt_version") for s in first["steps"] if s.node in ("write_sql", "candidates")
  }
  if config.writer_prompt not in writers:
    return None
  version = base_prompt_version(config)
  threshold = gate_threshold(config)
  if threshold is not None:
    version += f"@{threshold:.2f}"

  def state_of(trace: dict) -> AgentState:
    final = trace["final"]
    return AgentState(
      trace=trace["steps"],
      outcome=final.get("outcome"),
      confidence=final.get("confidence"),
      final_sql=final.get("final_sql"),
      retries=final.get("retries", 0),
    )

  if config.ask and first["final"].get("outcome") == "clarify":
    second_path = Path(trace_dir) / f"{run_id}-r2.jsonl"
    if not second_path.exists():
      return None
    second = read_trace(second_path)
    if second["final"] is None:
      return None
    return prediction_from_state(state_of(second), version, earlier=state_of(first), clarified=True)
  return prediction_from_state(state_of(first), version)


@dataclass
class AgentApps:
  """The compiled graphs of one agent condition, and what is needed to run them.

  app runs a question. app_after_answer, set only for conditions that ask, runs it again once the
  user has answered the clarifying question (its gate flags instead of asking twice).
  """

  config: AgentConfig
  app: object
  app_after_answer: object | None
  contexts: dict[str, ToolContext]
  runner: Callable
  prompt_version: str
  threshold: float | None
  traces: TraceDir | None
  client: Callable[[str], object]  # client(effort) -> a model client with this condition's model

  def run(self, state: AgentState, *, after_answer: bool = False) -> AgentState:
    graph = self.app_after_answer if after_answer and self.app_after_answer else self.app
    if self.traces is not None:
      self.traces.path(state["run_id"]).unlink(missing_ok=True)  # a rerun starts a fresh trace
    config_ = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": state["run_id"]}}
    with agent_run(state, config=self.config.name, prompt_version=self.prompt_version) as run:
      final = graph.invoke(state, config_)
      run.update(output=agent_output(final))
      return final


def build_agent_apps(
  config: AgentConfig,
  *,
  model: str,
  db_ids: list[str],
  max_tokens: int = 8000,
  trace_dir: Path | None = None,
  extra_nodes: Callable[[AgentConfig, dict], dict] | None = None,
  client_factory: Callable[[str], object] | None = None,
  runner: Callable | None = None,
  extra_contexts: dict[str, ToolContext] | None = None,
  cache_dir: Path | None = None,
  cache_read_only: bool = False,
) -> AgentApps:
  """Wire clients, tool contexts, the database runner and the graphs for one condition.

  extra_contexts adds databases that are not BIRD databases (the adversarial redteam table).
  cache_dir puts every model client behind the response cache (CI replays; cache_read_only never
  calls the model).
  """
  thinking = {"type": config.thinking}

  def client(effort: str, name: str = "call-model"):
    """A model client whose calls are Langfuse generations called `name` (their role)."""
    if client_factory is not None:
      return TracedClient(client_factory(effort), name)
    effort_ = effort if config.thinking == "adaptive" else None
    real = TracedClient(
      AnthropicClient(model=model, max_tokens=max_tokens, thinking=thinking, effort=effort_),
      name,
    )
    if cache_dir is not None:  # the cache sits outside the tracing: a replay is not a call
      return CachedClient(real, cache_dir, read_only=cache_read_only)
    return real

  conn = connect_readonly()
  contexts = {db: ToolContext.load(db, conn) for db in db_ids}  # reads schema once, main thread
  conn.close()
  contexts.update(extra_contexts or {})
  runner = TracedRunner(runner or ThreadRunner())  # each query a run-sql tool observation
  context_for = contexts.__getitem__

  if config.k > 0:
    nodes = {
      "candidates": make_candidates_node(
        client(config.writer_effort, "write-sql"),
        context_for,
        runner,
        k=config.k,
        prompt_version=config.writer_prompt,
      )
    }
    builder = build_vote_graph
  else:
    nodes = {
      "write_sql": make_sql_node(
        client(config.writer_effort, "write-sql"), context_for, prompt_version=config.writer_prompt
      ),
      "dry_run": make_dry_run_node(runner),
      "execute": make_execute_node(runner),
    }
    builder = build_graph
  if config.use_planner and config.k == 0:
    nodes["planner"] = make_planner_node(
      client("medium", "plan-approach"),
      context_for,
      prompt_version=config.planner_prompt,
      keep_approach=config.keep_approach,
    )
  if config.critic and config.k == 0:
    nodes["critic"] = make_critic_node(client("high", "critique-sql"), context_for)
  if extra_nodes is not None:  # the critic and clarification nodes (T12, T13) plug in here
    nodes.update(extra_nodes(config, {"client": client, "context_for": context_for, "run": runner}))

  traces = TraceDir(trace_dir) if trace_dir is not None else None
  prompt_version = base_prompt_version(config)

  threshold = None
  if config.ask:
    threshold = config.threshold if config.threshold is not None else load_threshold()
    clarify = make_clarify_node(client("medium", "ask-clarifying-question"), context_for)
    ask_gate = make_gate_node(Gate(threshold, "ask"), clarify)
    flag_gate = make_gate_node(Gate(threshold, "flag"))  # after the user answered: no more asking
    app = builder(traces=traces, checkpointer=InMemorySaver(), gate=ask_gate, **nodes)
    app_after_answer = builder(traces=traces, checkpointer=InMemorySaver(), gate=flag_gate, **nodes)
    prompt_version += f"@{threshold:.2f}"
  elif config.k > 0:
    # No asking first: answers below the threshold come back flagged low_confidence. With
    # gate_mode "flag_ask" they also carry an optional question; an answer to it reruns with the
    # flag-only gate (no second question).
    threshold = config.threshold if config.threshold is not None else load_threshold()
    flag_gate = make_gate_node(Gate(threshold, "flag"))
    if config.gate_mode == "flag_ask":
      clarify = make_clarify_node(client("medium", "ask-clarifying-question"), context_for)
      gate = make_gate_node(Gate(threshold, "flag_ask"), clarify)
      app_after_answer = builder(
        traces=traces, checkpointer=InMemorySaver(), gate=flag_gate, **nodes
      )
    else:
      gate, app_after_answer = flag_gate, None
    app = builder(traces=traces, checkpointer=InMemorySaver(), gate=gate, **nodes)
    prompt_version += f"@{threshold:.2f}"
  else:
    app = builder(traces=traces, checkpointer=InMemorySaver(), **nodes)
    app_after_answer = None

  return AgentApps(
    config, app, app_after_answer, contexts, runner, prompt_version, threshold, traces, client
  )


def build_agent_predictor(
  config: AgentConfig,
  *,
  model: str,
  db_ids: list[str],
  max_tokens: int = 8000,
  trace_dir: Path | None = None,
  extra_nodes: Callable[[AgentConfig, dict], dict] | None = None,
  client_factory: Callable[[str], object] | None = None,
  runner: Callable | None = None,
  cache_dir: Path | None = None,
  cache_read_only: bool = False,
):
  """Return predict(question) -> Prediction for one agent condition.

  client_factory(effort) and runner replace the real model client and database runner. They are
  for recording and replaying one run (scripts/run_agent.py) and for tests.
  """
  apps = build_agent_apps(
    config,
    model=model,
    db_ids=db_ids,
    max_tokens=max_tokens,
    trace_dir=trace_dir,
    extra_nodes=extra_nodes,
    client_factory=client_factory,
    runner=runner,
    cache_dir=cache_dir,
    cache_read_only=cache_read_only,
  )
  prompt_version = apps.prompt_version

  def predict(question) -> Prediction:
    run_id = f"q{question.question_id}"
    first = apps.run(
      new_state(
        question.question,
        question.db_id,
        evidence=question.evidence if config.use_evidence else "",
        run_id=run_id,
      )
    )
    if apps.app_after_answer is not None and first.get("outcome") == "clarify":
      # The evaluation plays the user: the answer to any clarifying question is the evidence hint.
      second = apps.run(
        new_state(
          question.question, question.db_id, evidence=question.evidence, run_id=run_id + "-r2"
        ),
        after_answer=True,
      )
      return prediction_from_state(second, prompt_version, earlier=first, clarified=True)
    return prediction_from_state(first, prompt_version)

  return predict
