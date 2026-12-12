"""Turn one BIRD database into CREATE TABLE-style prompt text (T4.1)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

# repo root is four levels up: schema_text.py -> catalog -> analyst -> src -> root
DEFAULT_PATH = Path(__file__).parents[3] / "data/minidev/MINIDEV/dev_tables.json"

_SAFE_IDENT = re.compile(r"[a-z_][a-z0-9_]*\Z")

# Postgres reserved words (including the ones reserved as function or type names).
_RESERVED = frozenset(
    """
    all analyse analyze and any array as asc asymmetric authorization binary both
    case cast check collate collation column concurrently constraint create cross
    current_catalog current_date current_role current_schema current_time
    current_timestamp current_user default deferrable desc distinct do else end
    except false fetch for foreign freeze from full grant group having ilike in
    initially inner intersect into is isnull join lateral leading left like limit
    localtime localtimestamp natural not notnull null offset on only or order outer
    overlaps placing primary references returning right select session_user similar
    some symmetric system_user table tablesample then to trailing true union unique
    user using variadic verbose when where window with
    """.split()
)


@dataclass(frozen=True)
class PgColumn:
    name: str  # exactly as Postgres stores it
    data_type: str
    is_nullable: bool


def quote_ident(name: str) -> str:
    """Quote an identifier only when Postgres would need it."""
    if _SAFE_IDENT.match(name) and name not in _RESERVED:
        return name
    return '"' + name.replace('"', '""') + '"'


def load_db_entry(db_id: str, tables_json: Path = DEFAULT_PATH) -> dict:
    """Return the dev_tables.json entry for db_id, or raise ValueError."""
    entries = json.loads(Path(tables_json).read_text())
    for entry in entries:
        if entry["db_id"] == db_id:
            return entry
    known = ", ".join(sorted(e["db_id"] for e in entries))
    raise ValueError(f"unknown db_id {db_id!r}; known: {known}")


def fetch_pg_columns(conn, table_names: list[str]) -> dict[str, list[PgColumn]]:
    """Read column facts from Postgres, keyed by lower-cased table name.

    Matching is case-insensitive because the T2 dump created tables with
    unquoted names, so Postgres stored them lower-cased.
    """
    lowered = [t.lower() for t in table_names]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name, column_name, data_type, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' AND lower(table_name) = ANY(%s) "
            "ORDER BY table_name, ordinal_position",
            (lowered,),
        )
        rows = cur.fetchall()
    conn.rollback()  # end the read-only transaction so the connection stays reusable
    out: dict[str, list[PgColumn]] = {}
    for table, column, data_type, nullable in rows:
        out.setdefault(table.lower(), []).append(PgColumn(column, data_type, nullable == "YES"))
    return out


def _find_column(pg_cols: list[PgColumn], json_name: str, table: str) -> PgColumn:
    for col in pg_cols:  # exact match first, in case two names differ only by case
        if col.name == json_name:
            return col
    for col in pg_cols:
        if col.name.lower() == json_name.lower():
            return col
    raise ValueError(f"column {json_name!r} of table {table!r} not found in Postgres")


def render_schema(entry: dict, pg_columns: dict[str, list[PgColumn]]) -> str:
    """Pure function: one dev_tables.json entry plus Postgres facts -> prompt text."""
    tables = entry["table_names_original"]
    json_cols = entry["column_names_original"]  # [[table_idx, name], ...], first is [-1, "*"]

    # Resolve every JSON column index to (table_idx, PgColumn) once.
    resolved: dict[int, tuple[int, PgColumn]] = {}
    for idx, (t_idx, name) in enumerate(json_cols):
        if t_idx < 0:
            continue
        table = tables[t_idx]
        if table.lower() not in pg_columns:
            raise ValueError(f"table {table!r} not found in Postgres")
        resolved[idx] = (t_idx, _find_column(pg_columns[table.lower()], name, table))

    # Primary keys: entries are an int, or a list of ints for a composite key.
    pk_idx: list[int] = []
    for pk in entry["primary_keys"]:
        pk_idx.extend(pk if isinstance(pk, list) else [pk])

    blocks = []
    for t_idx, table in enumerate(tables):
        lines = []
        pk_cols = [resolved[i][1].name for i in pk_idx if resolved[i][0] == t_idx]
        for col_table, col in resolved.values():
            if col_table != t_idx:
                continue
            line = f"  {quote_ident(col.name)} {col.data_type}"
            if not col.is_nullable and col.name not in pk_cols:
                line += " NOT NULL"
            lines.append(line)
        if pk_cols:
            lines.append(f"  PRIMARY KEY ({', '.join(quote_ident(c) for c in pk_cols)})")
        for src, dst in entry["foreign_keys"]:
            src_table, src_col = resolved[src]
            dst_table, dst_col = resolved[dst]
            if src_table != t_idx:
                continue
            lines.append(
                f"  FOREIGN KEY ({quote_ident(src_col.name)}) "
                f"REFERENCES {quote_ident(tables[dst_table].lower())} ({quote_ident(dst_col.name)})"
            )
        blocks.append(f"CREATE TABLE {quote_ident(table.lower())} (\n" + ",\n".join(lines) + "\n);")
    return "\n\n".join(blocks)


def schema_text(db_id: str, conn, tables_json: Path = DEFAULT_PATH) -> str:
    """Prompt text for one database. Raises ValueError for an unknown db_id."""
    entry = load_db_entry(db_id, tables_json)
    pg_columns = fetch_pg_columns(conn, entry["table_names_original"])
    return render_schema(entry, pg_columns)
