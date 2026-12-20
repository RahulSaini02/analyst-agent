"""Profile every column of a database and flag dirty values (T7.2 to T7.6)."""

from __future__ import annotations

import json
from pathlib import Path

from psycopg import sql

from analyst.catalog.schema_text import DEFAULT_PATH, fetch_pg_columns, load_db_entry

TEXT_TYPES = ("text", "character varying", "character")

# Regexes are run by Postgres over every non-null value of each text column
DATE_PATTERNS = {
    "date_iso": r"^\d{4}-\d{2}-\d{2}$",
    "datetime_iso": r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}",
    "date_slash": r"^\d{1,2}/\d{1,2}/\d{2,4}$",
    "date_compact_yyyymmdd": r"^(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])$",
}
PATTERNS = DATE_PATTERNS | {
    "digits_only": r"^\d+$",
    "numeric": r"^\s*[-+]?(\d+(\.\d*)?|\.\d+)\s*$",
    "leading_zero": r"^0\d+$",
    "month_yyyymm": r"^(19|20)\d{2}(0[1-9]|1[0-2])$",
    "clock_time": r"^(\d{1,2}:)?\d{1,2}:\d{2}(\.\d+)?$",
}
# Compared after trimming and lower-casing
PLACEHOLDERS = [
    "",
    "-",
    "--",
    "?",
    "n/a",
    "na",
    "nan",
    "nil",
    "none",
    "null",
    "unknown",
    "missing",
    "not available",
]
MOSTLY = 0.95  # share of non-null values needed to say what a column holds
SHORT_LABEL = 50  # casing and spacing are only checked up to this average length


def build_flags(
    total: int,
    hits: dict[str, int],
    placeholders: dict[str, int],
    average_length: float,
    casing_groups: list[list[str]],
    padded_rows: int,
) -> tuple[dict[str, float], list[dict]]:
    """Pure function: counts for one text column -> (pattern shares, dirty-value flags).

    total is the number of non-null values and hits is matches per pattern name.
    """
    if not total:
        return {}, []
    hits = {name: n for name, n in hits.items() if n}
    share = {name: n / total for name, n in hits.items()}
    flags = []

    if placeholders:
        flags.append({"flag": "placeholder_nulls", "values": placeholders})

    formats = {name: hits[name] for name in DATE_PATTERNS if name in hits}
    if len(formats) > 1:
        flags.append({"flag": "mixed_date_formats", "formats": formats})
    elif sum(share.get(name, 0) for name in DATE_PATTERNS) >= MOSTLY:
        flags.append({"flag": "date_stored_as_text", "formats": formats})

    numeric = share.get("numeric", 0)
    if numeric >= MOSTLY:
        # Casting a code such as "01100" to a number would lose the zero
        kind = (
            "digit_code_with_leading_zeros" if "leading_zero" in hits else "number_stored_as_text"
        )
        flags.append({"flag": kind, "share": round(numeric, 4)})
    elif numeric >= 0.5:
        flags.append({"flag": "mostly_numeric_with_text", "share": round(numeric, 4)})

    if average_length <= SHORT_LABEL:
        if casing_groups:
            flags.append(
                {
                    "flag": "inconsistent_casing",
                    "groups": len(casing_groups),
                    "examples": casing_groups[:5],
                }
            )
        if padded_rows:
            flags.append({"flag": "surrounding_whitespace", "rows": padded_rows})

    return {name: round(value, 4) for name, value in share.items()}, flags


def inspect_text_column(conn, table: str, column: str, schema: str = "public"):
    """Query the counts for one text column and return (patterns, flags)."""
    # No query parameters anywhere here: column names containing % would break them
    base = sql.SQL("WITH d AS (SELECT {c}::text AS v FROM {t} WHERE {c} IS NOT NULL) ").format(
        c=sql.Identifier(column), t=sql.Identifier(schema, table)
    )
    matches = sql.SQL(", ").join(
        sql.SQL("count(*) FILTER (WHERE v ~ {})").format(sql.Literal(regex))
        for regex in PATTERNS.values()
    )
    total, average_length, padded, *counts = conn.execute(
        base
        + sql.SQL(
            "SELECT count(*), avg(length(v)), count(*) FILTER (WHERE v <> btrim(v)), {} FROM d"
        ).format(matches)
    ).fetchone()
    if not total:
        return {}, []

    placeholders = conn.execute(
        base
        + sql.SQL(
            "SELECT v, count(*) FROM d WHERE lower(btrim(v)) = ANY({}::text[]) "
            "GROUP BY v ORDER BY 2 DESC, 1"
        ).format(sql.Literal(PLACEHOLDERS))
    ).fetchall()

    casing = []
    if average_length <= SHORT_LABEL:
        casing = conn.execute(
            base
            + sql.SQL(
                "SELECT array_agg(DISTINCT v) FROM d GROUP BY lower(v) "
                "HAVING count(DISTINCT v) > 1 ORDER BY lower(v)"
            )
        ).fetchall()

    return build_flags(
        total=total,
        hits=dict(zip(PATTERNS, counts, strict=True)),
        placeholders=dict(placeholders),
        average_length=float(average_length),
        casing_groups=[group for (group,) in casing],
        padded_rows=padded,
    )


def profile_column(
    conn,
    table: str,
    column: str,
    data_type: str,
    schema: str = "public",
    top_n: int = 10,
    sample_n: int = 5,
    max_len: int = 80,
) -> dict:
    """Type, distinct count, null rate, top values, samples, patterns and flags."""
    ids = {"c": sql.Identifier(column), "t": sql.Identifier(schema, table)}

    total, non_null, distinct = conn.execute(
        sql.SQL("SELECT count(*), count({c}), count(DISTINCT {c}::text) FROM {t}").format(**ids)
    ).fetchone()

    # Most frequent non-null values, ties broken by value so reruns match
    top = conn.execute(
        sql.SQL(
            "SELECT {c}::text, count(*) FROM {t} WHERE {c} IS NOT NULL "
            "GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {n}"
        ).format(**ids, n=sql.Literal(top_n))
    ).fetchall()

    # Pseudo-random but repeatable distinct values, to show the long tail
    samples = conn.execute(
        sql.SQL(
            "SELECT v FROM (SELECT DISTINCT {c}::text AS v FROM {t} "
            "WHERE {c} IS NOT NULL) d ORDER BY md5(v) LIMIT {n}"
        ).format(**ids, n=sql.Literal(sample_n))
    ).fetchall()

    patterns, flags = {}, []
    if data_type in TEXT_TYPES:
        patterns, flags = inspect_text_column(conn, table, column, schema)

    return {
        "column": column,
        "type": data_type,
        "row_count": total,
        "distinct_count": distinct,
        "null_rate": round((total - non_null) / total, 4) if total else None,
        "top_values": [(value[:max_len], n) for value, n in top],
        "samples": [value[:max_len] for (value,) in samples],
        "patterns": patterns,
        "flags": flags,
    }


def profile_database(
    conn, db_id: str, tables_json: Path = DEFAULT_PATH, timeout_ms: int = 60_000
) -> dict:
    """Profile every table of one BIRD database. Pass a read-only connection."""
    entry = load_db_entry(db_id, tables_json)
    columns = fetch_pg_columns(conn, entry["table_names_original"])
    conn.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
    try:
        tables = {
            table: [profile_column(conn, table, c.name, c.data_type) for c in columns[table]]
            for table in sorted(columns)
        }
    finally:
        conn.rollback()  # end the transaction so the connection stays reusable
    return {"db_id": db_id, "tables": tables}


def write_profiles(
    conn, out_dir: Path, tables_json: Path = DEFAULT_PATH, db_ids: list[str] | None = None
) -> list[Path]:
    """Write one <db_id>.json file per database and return the paths."""
    if db_ids is None:
        db_ids = [e["db_id"] for e in json.loads(Path(tables_json).read_text())]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for db_id in db_ids:
        profile = profile_database(conn, db_id, tables_json)
        path = out_dir / f"{db_id}.json"
        path.write_text(json.dumps(profile, indent=2, ensure_ascii=False))
        paths.append(path)
    return paths
