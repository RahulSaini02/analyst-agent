"""PII masking from sensitivity tags (T15.6).

Sensitive columns come from semantic_layer/sensitivity.yaml (reviewed, per database) plus a short
list of name patterns that are always sensitive (email, phone, ssn and so on). A query may still
filter on them or count them; what is masked is their values in the result, before the table is
shown and before the narrator sees it, so an answer cannot repeat them.

Which result columns hold sensitive values is decided from the SQL with sqlglot: a projection is
masked when it references a sensitive column and is not a COUNT, or when its output name is a
sensitive column name (this also covers SELECT *). Evaluation scoring never goes through this.
"""

from __future__ import annotations

import re
from pathlib import Path

import sqlglot
import yaml
from sqlglot import exp
from sqlglot.errors import SqlglotError

SENSITIVITY_PATH = Path(__file__).parents[3] / "semantic_layer/sensitivity.yaml"
MASK = "[masked]"
NAME_PATTERNS = re.compile(
  r"(e[-_]?mail|phone|mobile|ssn|social_security|passport|credit_card|card_number|iban|"
  r"street|home_address|password|api_key|secret)",
  re.IGNORECASE,
)


def load_sensitive(path: Path = SENSITIVITY_PATH) -> dict[str, set[str]]:
  """database -> lower-case names of its sensitive columns."""
  if not path.exists():
    return {}
  data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
  return {
    db: {column.lower() for columns in tables.values() for column in columns}
    for db, tables in data.items()
  }


def _is_sensitive(name: str, listed: set[str]) -> bool:
  return name.lower() in listed or bool(NAME_PATTERNS.search(name))


def _projections(sql: str) -> list[exp.Expression] | None:
  try:
    tree = sqlglot.parse_one(sql, read="postgres")
  except SqlglotError:
    return None
  while isinstance(tree, exp.SetOperation):
    tree = tree.this  # a UNION's columns come from its first SELECT
  return list(tree.expressions) if isinstance(tree, exp.Select) else None


def masked_columns(sql: str, columns: list[str], listed: set[str]) -> list[int]:
  """Indexes of result columns whose values must be masked."""
  masked = {i for i, name in enumerate(columns) if _is_sensitive(name, listed)}
  projections = _projections(sql)
  if projections is not None and len(projections) == len(columns):
    for i, projection in enumerate(projections):
      inner = projection.this if isinstance(projection, exp.Alias) else projection
      if isinstance(inner, exp.Count):
        continue  # counting sensitive values reveals none of them
      if any(_is_sensitive(c.name, listed) for c in projection.find_all(exp.Column)):
        masked.add(i)
  return sorted(masked)


def mask_rows(rows: list, indexes: list[int]) -> list[tuple]:
  """Replace the values at the given column indexes. NULLs stay NULL."""
  if not indexes:
    return [tuple(r) for r in rows]
  hide = set(indexes)
  return [
    tuple(MASK if i in hide and value is not None else value for i, value in enumerate(row))
    for row in rows
  ]
