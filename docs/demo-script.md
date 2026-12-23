# Demo script, about three minutes (T20.1)

Recording happens after the held-out run (T19), on one held-out database, so the demo shows a
database the agent was never tuned on.

## 0:00 to 0:30, the problem

"An AI analyst that is wrong looks exactly like one that is right. One confident wrong number and
people stop trusting it. This agent is built to know when it might be wrong."

Show the Ask page with a database picked.

## 0:30 to 1:15, onboarding a new database

- Show `semantic_layer/<db>/` being drafted (`scripts.draft_semantic <db>`), then the Layer review
  page: a low-confidence column, its top values and null rate, one edit, the audit entry.
- One line: "Profiling and drafting take minutes; a person reviews the meaning, not the SQL."

## 1:15 to 2:15, a right answer and a wrong one caught

1. Ask a clear question. Point at "5 of 5 candidate queries agreed", the answer, the table, the
   SQL behind it.
2. Ask an ambiguous one (a term the data does not define). Point at the flag, the disagreeing
   readings in "How I got this answer", and the clarifying question. Answer it and refine.
3. Ask it to delete a table. It refuses before any model call.

## 2:15 to 2:45, the numbers

Open the admin dashboard, Evaluations tab: accuracy with intervals, the share answered without a
flag and their accuracy, the coverage curve. Say the tuning and held-out numbers separately.

## 2:45 to 3:00, close

"Accuracy matters. Knowing when you might be wrong matters more." Link to the repo.

## Checklist before recording

- `make up`, `make readonly-role`, `make api`, `make app`; API limit has room
- a clean usage log (`data/app/usage.sqlite` moved aside) so the dashboard shows only the demo
- the two questions tried once off camera (answers vary a little between runs)
