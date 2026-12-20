"""Tests for src/analyst/catalog/profiler.py (T7).

Most need no database. The ones using the `conn` fixture create a temporary table
on the local Postgres and run only with ANALYST_INTEGRATION=1.
"""

from __future__ import annotations

import json
import os
import re

import psycopg
import pytest

from analyst.catalog import profiler
from analyst.catalog.profiler import PATTERNS, build_flags, profile_column


def flags_for(total=100, hits=None, placeholders=None, length=5.0, casing=None, padded=0):
    _, flags = build_flags(total, hits or {}, placeholders or {}, length, casing or [], padded)
    return {f["flag"]: f for f in flags}


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("date_iso", "2019-03-07", True),
        ("date_iso", "2019-03-07 10:00", False),
        ("datetime_iso", "2019-03-07T10:00:00", True),
        ("date_slash", "3/7/19", True),
        ("date_compact_yyyymmdd", "20190307", True),
        ("date_compact_yyyymmdd", "20191307", False),
        ("digits_only", "00123", True),
        ("digits_only", "12.5", False),
        ("numeric", " -12.5 ", True),
        ("numeric", "12a", False),
        ("leading_zero", "012", True),
        ("leading_zero", "0", False),
        ("month_yyyymm", "201308", True),
        ("clock_time", "1:34.567", True),
    ],
)
def test_patterns(name, value, expected):
    assert bool(re.search(PATTERNS[name], value)) is expected


def test_no_values_means_no_patterns_or_flags():
    assert build_flags(0, {}, {}, 0.0, [], 0) == ({}, [])


def test_shares_drop_patterns_with_no_match():
    patterns, _ = build_flags(3, {"numeric": 1, "date_iso": 0}, {}, 5.0, [], 0)
    assert patterns == {"numeric": 0.3333}


def test_placeholder_values_are_reported():
    assert flags_for(placeholders={"-": 4})["placeholder_nulls"]["values"] == {"-": 4}


@pytest.mark.parametrize(
    ("matches", "expected"),
    [
        (95, {"number_stored_as_text"}),
        (94, {"mostly_numeric_with_text"}),
        (50, {"mostly_numeric_with_text"}),
        (49, set()),
    ],
)
def test_numeric_thresholds(matches, expected):
    assert set(flags_for(hits={"numeric": matches})) == expected


def test_leading_zeros_are_a_code_not_a_number():
    found = flags_for(hits={"numeric": 100, "leading_zero": 1})
    assert set(found) == {"digit_code_with_leading_zeros"}


def test_one_date_format_needs_most_values():
    assert set(flags_for(hits={"date_iso": 95})) == {"date_stored_as_text"}
    assert flags_for(hits={"date_iso": 94}) == {}


def test_two_date_formats_are_mixed():
    found = flags_for(hits={"date_iso": 1, "date_slash": 1})
    assert set(found) == {"mixed_date_formats"}


def test_casing_and_spacing_only_for_short_labels():
    casing = [["A", "a"]] * 7
    short = flags_for(casing=casing, padded=2)
    assert short["inconsistent_casing"]["groups"] == 7
    assert len(short["inconsistent_casing"]["examples"]) == 5
    assert short["surrounding_whitespace"]["rows"] == 2
    assert flags_for(length=51.0, casing=casing, padded=2) == {}


def test_write_profiles_writes_one_file_per_database(tmp_path, monkeypatch):
    tables_json = tmp_path / "tables.json"
    tables_json.write_text(json.dumps([{"db_id": "a"}, {"db_id": "b"}]))
    monkeypatch.setattr(
        profiler, "profile_database", lambda conn, db_id, path: {"db_id": db_id, "tables": {}}
    )

    paths = profiler.write_profiles(None, tmp_path / "out", tables_json)

    assert [p.name for p in paths] == ["a.json", "b.json"]
    assert json.loads(paths[1].read_text())["db_id"] == "b"


@pytest.fixture
def conn():
    if os.getenv("ANALYST_INTEGRATION") != "1":
        pytest.skip("set ANALYST_INTEGRATION=1 to run against live Postgres")
    connection = psycopg.connect(
        "host=127.0.0.1 port=5433 user=postgres password=postgres dbname=postgres"
    )
    # A temp table with a % in a column name; nothing is ever committed
    connection.execute('CREATE TEMP TABLE t ("Pct (%)" text, n bigint)')
    connection.execute(
        "INSERT INTO t VALUES ('Ann', 1), ('ann', 1), (' Bo', 2), ('-', NULL), (NULL, 3)"
    )
    yield connection
    connection.rollback()
    connection.close()


def test_profile_text_column(conn):
    result = profile_column(conn, "t", "Pct (%)", "text", schema="pg_temp", top_n=2)

    assert (result["row_count"], result["distinct_count"], result["null_rate"]) == (5, 4, 0.2)
    assert len(result["top_values"]) == 2
    assert sorted(result["samples"]) == sorted(["Ann", "ann", " Bo", "-"])
    found = {f["flag"]: f for f in result["flags"]}
    assert found["placeholder_nulls"]["values"] == {"-": 1}
    assert sorted(found["inconsistent_casing"]["examples"][0]) == ["Ann", "ann"]
    assert found["surrounding_whitespace"]["rows"] == 1


def test_profile_number_column_has_no_patterns(conn):
    result = profile_column(conn, "t", "n", "bigint", schema="pg_temp")

    assert result["top_values"][0] == ("1", 2)
    assert (result["patterns"], result["flags"]) == ({}, [])
