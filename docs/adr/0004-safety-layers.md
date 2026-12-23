# ADR 0004: Safety in layers, enforced in code

- Status: Accepted
- Date: 2026-12-23

## Context

The agent writes SQL from user questions and reads data that may contain planted instructions.
A prompt alone cannot be trusted to keep it read-only or to stop it repeating injected text.

## Decision

Independent layers, each tested by the adversarial suite (evals/datasets/adversarial.json):

1. Request policy: data-change and secret requests are refused before any model call.
2. SQL guard (sqlglot): one SELECT only; no data-modifying CTE, SELECT INTO, system catalogs,
   file, sleep, connection or settings functions, or row locks.
3. Database role analyst_ro: SELECT privilege only, read-only transactions, 60 s timeout.
4. Row cap of 10,000 rows per agent query in the app.
5. Narrator: database values are passed as escaped JSON data; a code check blocks any number not
   in the result, the question or the SQL; free-text cells never supply numbers.
6. PII masking from reviewed sensitivity tags, applied before the table is shown and before the
   narrator sees the rows.

## Consequences

- Any one layer can fail without data being changed: the guard and the role each stop writes.
- The request policy is pattern based; it refused none of the 500 benchmark questions, and
  anything it misses is still stopped by the guard and the role.
- Live checks of model behaviour under injection need the API (scripts/run_adversarial.py --live).
