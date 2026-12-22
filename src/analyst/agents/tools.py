"""Read-only tools the planner can call (T11.2): tables, schema, layer notes, stored values.

Each tool is a plain function of a ToolContext and its arguments. None of them runs SQL: the
context holds the schema text, the semantic layer and the column profiles, all read up front.
A bad argument raises ToolError, and run_tool turns that into a message for the model, so a made
up table name costs one round trip instead of crashing the run.

Database values leave here inside <values> blocks. The planner prompt says they are data, never
instructions.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from analyst.catalog.schema_text import schema_text
from analyst.semantic.model import Table
from analyst.semantic.render import SEMANTIC_LAYER_DIR, load_tables, render_table

PROFILES_DIR = Path(__file__).parents[3] / "data/profiles"
MAX_TABLES_PER_CALL = 8
MAX_RESULT_CHARS = 6000
TOP_VALUES = 15
VALUE_CHARS = 60


class ToolError(Exception):
  """The model called a tool wrongly. The message goes back to it as the tool result."""


@dataclass(frozen=True)
class ToolContext:
  db_id: str
  tables: dict[str, Table]  # semantic layer tables by lower-case name
  schema: dict[str, str]  # CREATE TABLE text by lower-case name
  profile: dict[str, dict[str, dict]]  # table -> lower-case column -> profile entry

  @classmethod
  def load(
    cls,
    db_id: str,
    conn,
    layer_dir: Path = SEMANTIC_LAYER_DIR,
    profiles_dir: Path = PROFILES_DIR,
  ) -> ToolContext:
    layer = {t.table.lower(): t for t in load_tables(db_id, layer_dir)}
    path = profiles_dir / f"{db_id}.json"
    raw = json.loads(path.read_text(encoding="utf-8"))["tables"] if path.exists() else {}
    profile = {
      table.lower(): {c["column"].lower(): c for c in columns} for table, columns in raw.items()
    }
    return cls(db_id, layer, split_schema(schema_text(db_id, conn)), profile)


_CREATE = re.compile(r'^CREATE TABLE ("?)(.+?)\1 \(', re.MULTILINE)


def split_schema(text: str) -> dict[str, str]:
  """Split the CREATE TABLE text of a whole database into one block per table."""
  blocks = {}
  for block in text.split("\n\n"):
    match = _CREATE.match(block)
    if match:
      blocks[match.group(2).lower()] = block
  return blocks


def _cut(text: str) -> str:
  if len(text) <= MAX_RESULT_CHARS:
    return text
  return text[:MAX_RESULT_CHARS] + "\n[cut: result too long, ask for fewer tables]"


def _resolve_tables(ctx: ToolContext, names: Any) -> list[str]:
  if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
    raise ToolError("'tables' must be a non-empty list of table names.")
  if len(names) > MAX_TABLES_PER_CALL:
    raise ToolError(f"Ask for at most {MAX_TABLES_PER_CALL} tables per call.")
  resolved = []
  for name in names:
    key = name.strip().strip('"').lower()
    if key not in ctx.tables and key not in ctx.schema:
      raise ToolError(f"Unknown table {name!r}. Tables in this database: {', '.join(ctx.tables)}.")
    if key not in resolved:
      resolved.append(key)
  return resolved


def list_tables(ctx: ToolContext) -> str:
  lines = []
  for name, table in ctx.tables.items():
    first = re.split(r"(?<=[.!?])\s", re.sub(r"\s+", " ", table.description).strip())[0]
    lines.append(f"{name}: {first}")
  return "\n".join(lines)


def get_schema(ctx: ToolContext, tables: Any) -> str:
  names = _resolve_tables(ctx, tables)
  return _cut("\n\n".join(ctx.schema[n] for n in names if n in ctx.schema))


def get_layer(ctx: ToolContext, tables: Any) -> str:
  names = _resolve_tables(ctx, tables)
  return _cut("\n\n".join(render_table(ctx.tables[n]) for n in names if n in ctx.tables))


def _clean_value(value: Any) -> str:
  text = re.sub(r"\s+", " ", str(value)).strip()
  return text if len(text) <= VALUE_CHARS else text[: VALUE_CHARS - 1] + "…"


def get_column_values(ctx: ToolContext, table: Any, column: Any) -> str:
  if not isinstance(table, str) or not isinstance(column, str):
    raise ToolError("'table' and 'column' must be strings.")
  (key,) = _resolve_tables(ctx, [table])
  columns = ctx.profile.get(key)
  if not columns:
    raise ToolError(f"No value profile is available for table {table!r}.")
  entry = columns.get(column.strip().strip('"').lower())
  if entry is None:
    raise ToolError(f"Unknown column {column!r} in {key}. Columns: {', '.join(columns)}.")
  top = entry.get("top_values", [])[:TOP_VALUES]
  shown = ", ".join(f"'{_clean_value(v)}' ({n})" for v, n in top)
  note = ""
  if entry.get("distinct_count", 0) > len(top):
    note = f" (top {len(top)} of {entry['distinct_count']} distinct values)"
  head = (
    f'<values table="{key}" column="{entry["column"]}" type="{entry.get("type", "")}" '
    f'rows="{entry.get("row_count", "")}" distinct="{entry.get("distinct_count", "")}" '
    f'null_rate="{entry.get("null_rate", "")}">'
  )
  return _cut(f"{head}\n{shown}{note}\n</values>")


TOOL_SPECS: list[dict] = [
  {
    "name": "list_tables",
    "description": "List every table of the database with a one-line description.",
    "input_schema": {"type": "object", "properties": {}},
  },
  {
    "name": "get_schema",
    "description": "CREATE TABLE text (columns, types, keys, foreign keys) for the named tables.",
    "input_schema": {
      "type": "object",
      "properties": {"tables": {"type": "array", "items": {"type": "string"}}},
      "required": ["tables"],
    },
  },
  {
    "name": "get_layer",
    "description": (
      "Semantic layer notes for the named tables: what each column means, what stored values "
      "mean, and caveats such as NULL rates, placeholders and join pitfalls."
    ),
    "input_schema": {
      "type": "object",
      "properties": {"tables": {"type": "array", "items": {"type": "string"}}},
      "required": ["tables"],
    },
  },
  {
    "name": "get_column_values",
    "description": (
      "The most common stored values of one column, with counts and the NULL rate. Use it to "
      "check how a value is spelled before filtering on it."
    ),
    "input_schema": {
      "type": "object",
      "properties": {"table": {"type": "string"}, "column": {"type": "string"}},
      "required": ["table", "column"],
    },
  },
]


def submit_plan_spec(allow_clarify: bool) -> dict:
  routes = ["answer", "clarify", "refuse"] if allow_clarify else ["answer", "refuse"]
  return {
    "name": "submit_plan",
    "description": "Finish planning. Call this once, when you know which tables the query needs.",
    "input_schema": {
      "type": "object",
      "properties": {
        "route": {"type": "string", "enum": routes},
        "tables": {"type": "array", "items": {"type": "string"}},
        "approach": {
          "type": "string",
          "description": "2 to 5 sentences: columns, joins, exact filter values, pitfalls.",
        },
        "clarifying_question": {"type": "string"},
        "refusal_reason": {"type": "string"},
      },
      "required": ["route", "approach"],
    },
  }


def run_tool(ctx: ToolContext, name: str, arguments: Any) -> tuple[str, bool]:
  """Run one planner tool. Returns (text for the model, is_error). Never raises."""
  args = arguments if isinstance(arguments, dict) else {}
  try:
    if name == "list_tables":
      return list_tables(ctx), False
    if name == "get_schema":
      return get_schema(ctx, args.get("tables")), False
    if name == "get_layer":
      return get_layer(ctx, args.get("tables")), False
    if name == "get_column_values":
      return get_column_values(ctx, args.get("table"), args.get("column")), False
    return (
      f"Unknown tool {name!r}. Available: list_tables, get_schema, get_layer, get_column_values.",
      True,
    )
  except ToolError as error:
    return str(error), True
