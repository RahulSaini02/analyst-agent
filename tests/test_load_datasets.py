"""Tests for scripts/load_datasets.py."""

from __future__ import annotations

import json
import os

# import the module under test
import sys
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import load_datasets as ld

# ---------------------------------------------------------------------------
# OWNER_LINE_RE regex
# ---------------------------------------------------------------------------

OWNER_LINES = [
    "ALTER TABLE public.account OWNER TO xiaolongli;\n",
    "ALTER TABLE account OWNER TO someuser;\n",
    "ALTER SEQUENCE account_id_seq OWNER TO root;\n",
    "ALTER VIEW my_view OWNER TO admin;\n",
]

NON_OWNER_LINES = [
    "CREATE TABLE public.account (\n",
    "    account_id bigint NOT NULL,\n",
    "INSERT INTO account VALUES (1, 2);\n",
    "SET statement_timeout = 0;\n",
    "-- ALTER TABLE account OWNER TO xiaolongli;\n",  # commented out
]


@pytest.mark.parametrize("line", OWNER_LINES)
def test_owner_line_re_matches(line):
    assert ld.OWNER_LINE_RE.match(line), f"Expected match for: {line!r}"


@pytest.mark.parametrize("line", NON_OWNER_LINES)
def test_owner_line_re_no_match(line):
    assert not ld.OWNER_LINE_RE.match(line), f"Expected no match for: {line!r}"


# ---------------------------------------------------------------------------
# extract_zip
# ---------------------------------------------------------------------------


def test_extract_zip_skips_when_already_extracted(tmp_path, capsys):
    extract_dir = tmp_path / "minidev"
    extract_dir.mkdir()

    with (
        patch.object(ld, "ZIP_PATH", tmp_path / "minidev_0703.zip"),
        patch.object(ld, "EXTRACT_DIR", extract_dir),
    ):
        ld.extract_zip()

    assert "Already extracted" in capsys.readouterr().out


def test_extract_zip_exits_when_zip_missing(tmp_path):
    with (
        patch.object(ld, "ZIP_PATH", tmp_path / "missing.zip"),
        patch.object(ld, "EXTRACT_DIR", tmp_path / "minidev"),
    ):
        with pytest.raises(SystemExit):
            ld.extract_zip()


def test_extract_zip_extracts(tmp_path):
    zip_path = tmp_path / "minidev_0703.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("minidev/MINIDEV/dev_tables.json", "[]")

    extract_dir = tmp_path / "minidev"

    with (
        patch.object(ld, "ZIP_PATH", zip_path),
        patch.object(ld, "EXTRACT_DIR", extract_dir),
        patch.object(ld, "DATA_DIR", tmp_path),
    ):
        ld.extract_zip()

    assert extract_dir.exists()


# ---------------------------------------------------------------------------
# list_databases
# ---------------------------------------------------------------------------


def test_list_databases(tmp_path):
    payload = [
        {"db_id": "financial", "table_names_original": ["account", "card"]},
        {"db_id": "toxicology", "table_names_original": ["atom", "bond"]},
    ]
    tables_json = tmp_path / "dev_tables.json"
    tables_json.write_text(json.dumps(payload))

    with patch.object(ld, "TABLES_JSON", tables_json):
        result = ld.list_databases()

    assert result == {
        "financial": ["account", "card"],
        "toxicology": ["atom", "bond"],
    }


def test_list_databases_all_11(tmp_path):
    """Smoke test: real dev_tables.json has exactly 11 databases."""
    real_json = (
        Path(__file__).resolve().parent.parent / "data" / "minidev" / "MINIDEV" / "dev_tables.json"
    )
    if not real_json.exists():
        pytest.skip("BIRD data not extracted yet")

    result = ld.list_databases()
    assert len(result) == 11
    assert all(isinstance(tables, list) and len(tables) > 0 for tables in result.values())


# ---------------------------------------------------------------------------
# db_exists / create_db / drop_db  (mocked psycopg)
# ---------------------------------------------------------------------------


def _mock_conn(fetchone_return):
    conn = MagicMock()
    conn.__enter__ = lambda s: s
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchone.return_value = fetchone_return
    return conn


def test_db_exists_true():
    with patch("psycopg.connect", return_value=_mock_conn((1,))):
        assert ld.db_exists() is True


def test_db_exists_false():
    with patch("psycopg.connect", return_value=_mock_conn(None)):
        assert ld.db_exists() is False


def test_create_db_calls_execute():
    conn = _mock_conn(None)
    with patch("psycopg.connect", return_value=conn):
        ld.create_db()
    sql = conn.execute.call_args[0][0]
    assert "CREATE DATABASE" in sql


def test_drop_db_calls_execute():
    conn = _mock_conn(None)
    with patch("psycopg.connect", return_value=conn):
        ld.drop_db()
    sql = conn.execute.call_args[0][0]
    assert "DROP DATABASE" in sql


# ---------------------------------------------------------------------------
# Integration test: full load + verify (requires running Postgres + data)
# ---------------------------------------------------------------------------

INTEGRATION = pytest.mark.skipif(
    os.getenv("ANALYST_INTEGRATION") != "1",
    reason="set ANALYST_INTEGRATION=1 to run against live Postgres",
)


@INTEGRATION
def test_full_load_and_verify():
    """Drop, load, and verify row counts on the real database."""
    if ld.db_exists():
        ld.drop_db()
    ld.create_db()
    ld.load_dump()
    assert ld.verify_row_counts() is True
