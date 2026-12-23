# ADR 0002: Confidence from agreement between candidate queries

- Status: Accepted
- Date: 2026-12-22

## Context

The agent must say when it may be wrong. T12 used an LLM critic for confidence: it ranked answers
only moderately well (AUC 0.71), was overconfident, and its retries fixed none of 29 rejected
answers on Haiku 5.5.

## Decision

Write 5 SQL candidates from the same prompt, run all of them, group equal results (compared as
sets) and take the biggest group. Confidence is the share of candidates in that group. The
deployed agent answers without a flag only at 5 of 5.

## Alternatives considered

- LLM critic (T12): weaker signal, more cost, no accuracy gain.
- LLM selector over split votes: picked worse than the majority (14 vs 16 right of 32).
- Higher reasoning effort: no gain on an 80-question sample.

## Consequences

- About 5 times the writer calls per question, mostly offset by prompt caching.
- Agreement does not catch a consistent misreading: 13% of unanimous Opus answers still miss
  BIRD's gold, most of them where the gold itself is disputed (docs/agent_v_results.md).
