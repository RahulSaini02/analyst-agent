# ADR 0001: LangGraph for agent orchestration

- Status: Accepted
- Date: 2026-12-07

## Context

The agent runs planner, SQL agent, critic and narrator with capped retries. We need to control
the loop, the order of steps and the agent's state, so that a failed run can be retraced and
restarted from an earlier state.

## Decision

Use LangGraph as an explicit state graph. Call Claude through the `anthropic` SDK behind our own
thin model interface.

## Alternatives considered

- Claude Agent SDK: it supplies its own agent loop, and we want to define the loop ourselves.
- Strands SDK: listed as an option in the project plan, not chosen for this build.

## Consequences

- Retracing and resuming need a checkpointer. Use a persistent one (Postgres), because an
  in-memory checkpointer loses state when the process stops.
- Resuming from a checkpoint runs the later steps again, so model calls may return different
  output. Exact replay also needs recorded model responses.
- We write and maintain the graph, state schema and retry rules ourselves.
