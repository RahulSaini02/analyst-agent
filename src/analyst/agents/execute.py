"""The execute node (T11.5): run the planned query and keep a summary of the result.

Only a query that passed the dry run reaches this node. The runner is passed in (read-only
connection, statement timeout), so tests use a fake. The state keeps a ResultSummary, not the
whole result: the row count, the column names, the first rows, NULL counts and duplicate rows.

A run-time error (division by zero, a bad cast, a timeout) is saved on the attempt. EXPLAIN cannot
predict these because they depend on the data, so route_after_execute sends them back to the SQL
writer within the same retry budget as an EXPLAIN failure.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from analyst.agents.state import AgentState, TraceStep, retries_left, summarize_rows
from analyst.connectors.sql_runner import RunResult

ERROR_CHARS = 600


def make_execute_node(run: Callable[[str], RunResult]):
  def execute_node(state: AgentState) -> dict:
    attempt = state["attempts"][-1]
    result = run(attempt.sql)

    if result.rows is None:
      error = (result.error or "The query failed.")[:ERROR_CHARS]
      updated = attempt.model_copy(
        update={"executed": True, "error": error, "error_type": result.error_type}
      )
      summary = f"attempt {attempt.number}: {result.error_type or 'error'}"
      data = {"attempt": attempt.number, "ok": False, "error_type": result.error_type}
    else:
      result_summary = summarize_rows(result.rows, result.columns)
      updated = attempt.model_copy(update={"executed": True, "result": result_summary})
      summary = f"attempt {attempt.number}: {result_summary.row_count} rows"
      data = {
        "attempt": attempt.number,
        "ok": True,
        "row_count": result_summary.row_count,
        "columns": result_summary.columns,
        "duplicate_rows": result_summary.duplicate_rows,
      }
      error = None

    step = TraceStep(
      index=len(state.get("trace", [])),
      node="execute",
      summary=summary,
      latency_s=result.latency_s,
      error=error,
      data=data,
    )
    return {"attempts": [updated], "trace": [step]}

  return execute_node


def route_after_execute(state: AgentState) -> Literal["ok", "retry", "finish"]:
  """ok: the query ran. retry: it failed and retries remain. finish: it failed for good."""
  if state["attempts"][-1].ran_clean:
    return "ok"
  return "retry" if retries_left(state) > 0 else "finish"
