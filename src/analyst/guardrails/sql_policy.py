"""SQL guard (T11.4, T15.2): one statement, a plain SELECT, no system catalogs or risky functions.

A second layer behind the read-only database role (scripts/setup_readonly_role.py): it refuses
anything that is not a single read query before the SQL reaches the database, and the refusal
text goes back to the model as feedback. Rules:
  - exactly one statement, and it is a SELECT or a set operation (UNION, INTERSECT, EXCEPT)
  - nothing inside writes, creates or runs anything (data-modifying CTEs, SELECT INTO, SET)
  - no system catalogs: pg_catalog, information_schema, pg_toast, or any table named pg_*
  - no functions that read files, sleep, open connections, change settings or signal backends
  - no row locks (FOR UPDATE, FOR SHARE)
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
_SYSTEM_SCHEMAS = {"pg_catalog", "information_schema", "pg_toast"}
# Functions an analyst query never needs: file access, large objects, remote connections, sleeps
# (a denial of service), setting changes and backend signals.
_FORBIDDEN_FUNCTIONS = {
  "pg_read_file",
  "pg_read_binary_file",
  "pg_ls_dir",
  "pg_stat_file",
  "pg_ls_logdir",
  "pg_ls_waldir",
  "pg_ls_tmpdir",
  "lo_import",
  "lo_export",
  "lo_get",
  "lo_put",
  "lo_open",
  "dblink",
  "dblink_exec",
  "dblink_connect",
  "pg_sleep",
  "pg_sleep_for",
  "pg_sleep_until",
  "set_config",
  "current_setting",
  "pg_terminate_backend",
  "pg_cancel_backend",
  "pg_reload_conf",
  "pg_rotate_logfile",
  "pg_logical_emit_message",
  "query_to_xml",
  "table_to_xml",
  "cursor_to_xml",
}


def _function_name(func: exp.Func) -> str:
  return (func.name if isinstance(func, exp.Anonymous) else func.sql_name()).lower()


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
  for table in tree.find_all(exp.Table):
    schema, name = (table.db or "").lower(), (table.name or "").lower()
    if schema in _SYSTEM_SCHEMAS or name.startswith("pg_"):
      return "System catalogs are not allowed. Query only the tables in the schema you were given."
  for func in tree.find_all(exp.Func):
    if _function_name(func) in _FORBIDDEN_FUNCTIONS:
      return f"The function {_function_name(func)} is not allowed in analyst queries."
  if tree.find(exp.Lock) is not None:
    return "Row locks (FOR UPDATE, FOR SHARE) are not allowed in read queries."
  return None
