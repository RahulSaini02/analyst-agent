"""Turn one BIRD database into prompt text"""

import re
from pathlib import Path

import yaml

from analyst.catalog.schema_text import quote_ident
from analyst.semantic.model import Table
from analyst.semantic.retrieve import select_tables

SEMANTIC_LAYER_DIR = Path(__file__).parents[3] / "semantic_layer"


def load_tables(database: str, layer_dir: Path = SEMANTIC_LAYER_DIR) -> list[Table]:
  """Load the non-rejected tables of one database, sorted by file name."""
  db_dir = layer_dir / database
  files = sorted(db_dir.glob("*.yaml"))
  if not files:
    raise FileNotFoundError(f"no semantic layer YAML files in {db_dir}")

  tables = []
  for path in files:
    table = Table.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if table.source != "human_rejected":
      tables.append(table)
  return tables


def render_layer(database: str, layer_dir: Path = SEMANTIC_LAYER_DIR) -> str:
  """Render every approved table of one database as prompt text (the full layer)."""
  return "\n\n".join(render_table(t) for t in load_tables(database, layer_dir))


def render_for_question(tables: list[Table], question: str, k: int = 4) -> str:
  """Lean text for only the tables the question needs. Empty string when nothing matches."""
  by_name = {t.table: t for t in tables}
  names = select_tables(question, tables, k=k)
  return "\n\n".join(render_table(by_name[n], lean=True) for n in names)


def _clean(text: str) -> str:
  """Collapse folded YAML line breaks and repeated spaces into one line."""
  return re.sub(r"\s+", " ", text).strip()


# Lean mode drops what the CREATE TABLE schema or the column name already says.
_FIRST_SENTENCE = re.compile(r"^(.+?[.!?])(?:\s|$)")
_KEY_ONLY = re.compile(
  r"\b(joins? to|references|primary key|unique identifier|foreign key)\b", re.I
)
_TYPE_FILLER = re.compile(r"^stored as (a |an )?(proper |native )?[\w ]{0,20}(type)?\.?$", re.I)


_YES_NO = re.compile(r"^(yes|no|true|false|1|0)\b", re.I)


def _trivial_values(values: dict) -> bool:
  """True for value maps that say nothing the stored values do not: identity or 0/1 yes/no."""
  if not values:
    return False
  if all(_clean(str(k)).lower() == _clean(str(v)).lower() for k, v in values.items()):
    return True
  return set(map(str, values)) <= {"0", "1"} and all(
    _YES_NO.match(_clean(str(v))) for v in values.values()
  )


def _first_sentence(text: str) -> str:
  text = _clean(text)
  match = _FIRST_SENTENCE.match(text)
  return match.group(1) if match else text


def render_table(table: Table, lean: bool = False) -> str:
  """One table block. Names are quoted exactly as the schema prompt quotes them.

  lean=True is the trimmed form: first sentence of the table description, no JOIN lines (the
  schema already lists foreign keys), no key-only columns, no type-filler notes, and no value
  maps that only restate the stored values (identity maps, 0/1 yes/no).
  """
  description = _first_sentence(table.description) if lean else _clean(table.description)
  lines = [f"TABLE {quote_ident(table.table)}: {description}"]

  for name, col in table.columns.items():
    if col.source == "human_rejected":
      continue
    notes = _clean(col.notes)
    if lean:
      if _TYPE_FILLER.match(notes):
        notes = ""
      if not col.values and not notes and _KEY_ONLY.search(col.description):
        continue
    line = f"  {quote_ident(name)}: {_clean(col.description)}"
    if notes:
      line += f" Note: {notes}"
    lines.append(line)

    if col.values and not (lean and _trivial_values(col.values)):
      pairs = "; ".join(f"'{k}' = {_clean(str(v))}" for k, v in col.values.items())
      lines.append(f"    values: {pairs}")

  if not lean:
    for j in table.joins:
      if j.source != "human_rejected":
        ref_table, _, ref_column = j.references.partition(".")
        target = f"{quote_ident(ref_table)}.{quote_ident(ref_column)}"
        lines.append(f"  JOIN {quote_ident(j.column)} -> {target}")

  return "\n".join(lines)
