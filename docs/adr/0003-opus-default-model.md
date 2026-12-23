# ADR 0003: Claude Opus 5.5 as the default writer

- Status: Accepted (owner confirmed "keep opus 5.5 for now", 2026-12-22)
- Date: 2026-12-22

## Context

The owner planned Haiku 5.5 for development and Sonnet 5.5 after testing. With the vote agent,
Sonnet reached 58.6% strict accuracy on the tuning split.

## Decision

Opus 5.5 writes the candidates; Haiku 5.5 writes the plain-English answer.

## Evidence

Same pipeline and questions: Opus 80.1% vs Sonnet 58.6% (+21.5 points, 95% CI 17.2 to 25.9;
80 questions only Opus got right, 1 only Sonnet). Cost per question 0.030 USD vs 0.021 USD.

## Consequences

- Higher price per token (4 and 20 USD per million vs 2 and 10), partly offset by fewer tokens.
- Asking before answering (agent_f) helped Haiku and Sonnet but not Opus, so the deployed agent
  flags instead of blocking on a question.
- Settings allow `ANALYST_MODEL=claude-sonnet-5-5` with `ANALYST_CONFIG=agent_f` for lower cost.
