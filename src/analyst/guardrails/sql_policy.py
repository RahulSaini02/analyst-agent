"""First SQL guard (T11.4): one statement, and it must be a plain SELECT.

This is the start of the allowlist planned for T15.2. The database role is already read-only, so
this is a second layer: it refuses anything that is not a single read query before the SQL
reaches the database, and the refusal text goes back to the model as feedback.

T15 will extend it with the system-catalog allowlist and the other rules from CLAUDE.md.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

# Nodes that mean the statement writes, creates or runs something, wherever they appear
# (a data-modifying CTE hides an INSERT or DELETE inside a WITH).
_FORBIDDEN = tuple(
  getattr(exp, name)
  for name in (
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Drop",
    "Create",
    "Alter",
    "AlterTable",
    "TruncateTable",
    "Command",
    "Copy",
    "Grant",
    "Set",
    "Use",
    "Transaction",
    "Commit",
    "Rollback",
  )
  if hasattr(exp, name)
)
_QUERY_ROOTS = (exp.Select, exp.SetOperation)


def check_select_only(sql: str) -> str | None:
  """Return None if sql is one plain read query, else a short reason for the model."""
  if not sql or not sql.strip().rstrip(";").strip():
    return "The query is empty. Write one SELECT statement."
  try:
    statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
  except SqlglotError as error:
    return f"The query could not be parsed as PostgreSQL: {str(error).splitlines()[0][:200]}"
  if len(statements) != 1:
    return "Only one statement is allowed. Write a single SELECT."
  tree = statements[0]
  if not isinstance(tree, _QUERY_ROOTS):
    return f"Only SELECT queries are allowed, not {type(tree).__name__.upper()}."
  forbidden = tree.find(*_FORBIDDEN)
  if forbidden is not None:
    return f"Only read queries are allowed: found {type(forbidden).__name__.upper()} inside."
  if isinstance(tree, exp.Select) and tree.args.get("into"):
    return "SELECT ... INTO creates a table and is not allowed."
  return None
