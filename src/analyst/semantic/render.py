"""Turn one BIRD database into prompt text"""

import re
from pathlib import Path

import yaml

from analyst.catalog.schema_text import quote_ident
from analyst.semantic.model import Table

SEMANTIC_LAYER_DIR = Path(__file__).parents[3] / "semantic_layer"


def render_layer(database: str, layer_dir: Path = SEMANTIC_LAYER_DIR) -> str:
  """Render every approved table of one database as prompt text."""
  db_dir = layer_dir / database
  files = sorted(db_dir.glob("*.yaml"))
  if not files:
    raise FileNotFoundError(f"no semantic layer YAML files in {db_dir}")

  blocks = []
  for path in files:
    table = Table.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if table.source == "human_rejected":
      continue
    blocks.append(render_table(table))
  return "\n\n".join(blocks)


def _clean(text: str) -> str:
  """Collapse folded YAML line breaks and repeated spaces into one line."""
  return re.sub(r"\s+", " ", text).strip()


def render_table(table: Table) -> str:
  """One table block. Names are quoted exactly as the schema prompt quotes them."""
  lines = [f"TABLE {quote_ident(table.table)}: {_clean(table.description)}"]

  for name, col in table.columns.items():
    if col.source == "human_rejected":
      continue
    line = f"  {quote_ident(name)}: {_clean(col.description)}"
    if col.notes:
      line += f" Note: {_clean(col.notes)}"
    lines.append(line)

    if col.values:
      pairs = "; ".join(f"'{k}' = {_clean(str(v))}" for k, v in col.values.items())
      lines.append(f"    values: {pairs}")

  for j in table.joins:
    if j.source != "human_rejected":
      ref_table, _, ref_column = j.references.partition(".")
      target = f"{quote_ident(ref_table)}.{quote_ident(ref_column)}"
      lines.append(f"  JOIN {quote_ident(j.column)} -> {target}")

  return "\n".join(lines)
