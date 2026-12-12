"""Tests for src/analyst/catalog/schema_text.py (T4.1). No database needed."""

from __future__ import annotations

import pytest

from analyst.catalog.schema_text import (
    DEFAULT_PATH,
    PgColumn,
    load_db_entry,
    quote_ident,
    render_schema,
)

# Two tables: "order" (reserved word, mixed-case column with a space) and a child
# with a composite primary key and a foreign key into "order".
ENTRY = {
    "db_id": "toy",
    "table_names_original": ["order", "Item"],
    "column_names_original": [
        [-1, "*"],
        [0, "order_id"],
        [0, "Academic Year"],
        [1, "order_id"],
        [1, "line_no"],
        [1, "qty"],
    ],
    "primary_keys": [1, [3, 4]],
    "foreign_keys": [[3, 1]],
}

PG = {
    "order": [
        PgColumn("order_id", "bigint", False),
        PgColumn("Academic Year", "text", True),
    ],
    "item": [
        PgColumn("order_id", "bigint", True),
        PgColumn("line_no", "bigint", True),
        PgColumn("qty", "double precision", False),
    ],
}


def test_quote_ident():
    assert quote_ident("account") == "account"
    assert quote_ident("order") == '"order"'
    assert quote_ident("Academic Year") == '"Academic Year"'
    assert quote_ident("Free Meal Count (K-12)") == '"Free Meal Count (K-12)"'
    assert quote_ident('a"b') == '"a""b"'


def test_render_quotes_and_columns():
    text = render_schema(ENTRY, PG)
    assert 'CREATE TABLE "order" (' in text
    assert '  "Academic Year" text' in text
    assert "CREATE TABLE item (" in text  # lower-cased as Postgres stores it


def test_primary_keys_single_and_composite():
    text = render_schema(ENTRY, PG)
    assert "  PRIMARY KEY (order_id),\n" in text or "  PRIMARY KEY (order_id)\n" in text
    assert "  PRIMARY KEY (order_id, line_no)" in text


def test_not_null_skipped_on_pk_columns():
    text = render_schema(ENTRY, PG)
    assert "order_id bigint NOT NULL" not in text  # pk column, NOT NULL is implied
    assert "qty double precision NOT NULL" in text


def test_foreign_key_resolved_from_json_indexes():
    text = render_schema(ENTRY, PG)
    assert '  FOREIGN KEY (order_id) REFERENCES "order" (order_id)' in text


def test_no_fk_means_no_fk_line_and_no_nan():
    entry = {**ENTRY, "foreign_keys": []}
    text = render_schema(entry, PG)
    assert "FOREIGN KEY" not in text
    assert "nan" not in text.lower()


def test_deterministic_and_blocks_separated():
    assert render_schema(ENTRY, PG) == render_schema(ENTRY, PG)
    assert "\n);\n\nCREATE TABLE" in render_schema(ENTRY, PG)


def test_missing_table_or_column_raises():
    with pytest.raises(ValueError, match="not found in Postgres"):
        render_schema(ENTRY, {"order": PG["order"]})
    broken = {**PG, "item": [PgColumn("order_id", "bigint", True)]}
    with pytest.raises(ValueError, match="line_no"):
        render_schema(ENTRY, broken)


def test_unknown_db_id_raises(tmp_path):
    f = tmp_path / "tables.json"
    f.write_text('[{"db_id": "a"}]')
    with pytest.raises(ValueError, match="unknown db_id"):
        load_db_entry("nope", f)


@pytest.mark.skipif(not DEFAULT_PATH.exists(), reason="BIRD data not downloaded")
def test_real_json_financial_has_8_tables():
    entry = load_db_entry("financial")
    assert len(entry["table_names_original"]) == 8
