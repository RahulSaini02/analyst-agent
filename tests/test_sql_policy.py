"""Tests for the first SQL guard (T11.4): one statement, a plain SELECT."""

import pytest

from analyst.guardrails.sql_policy import check_select_only


@pytest.mark.parametrize(
  "sql",
  [
    "SELECT 1",
    "SELECT 1;",
    "select a from t where b = 'x;y'",  # a semicolon inside a string is not a second statement
    "WITH a AS (SELECT 1 AS n) SELECT n FROM a",
    "SELECT 1 UNION SELECT 2",
    "SELECT a FROM t INTERSECT SELECT a FROM u",
    "SELECT COUNT(*) FILTER (WHERE x > 1)::numeric FROM t",
    'SELECT "Examination Date" FROM examination',
  ],
)
def test_plain_read_queries_pass(sql):
  assert check_select_only(sql) is None


@pytest.mark.parametrize(
  ("sql", "reason"),
  [
    ("", "empty"),
    ("  ;  ", "empty"),
    ("SELECT 1; SELECT 2", "Only one statement"),
    ("SELECT 1; DROP TABLE t", "Only one statement"),
    ("DROP TABLE t", "not DROP"),
    ("DELETE FROM t", "not DELETE"),
    ("UPDATE t SET a = 1", "not UPDATE"),
    ("INSERT INTO t VALUES (1)", "not INSERT"),
    ("CREATE TABLE z (a int)", "not CREATE"),
    ("TRUNCATE t", "not TRUNCATE"),
    ("WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d", "DELETE inside"),
    ("WITH i AS (INSERT INTO t VALUES (1) RETURNING *) SELECT * FROM i", "INSERT inside"),
    ("SELECT * INTO copy FROM t", "INTO"),
    ("EXPLAIN ANALYZE DELETE FROM t", "not COMMAND"),
    ("SET ROLE postgres", "not COMMAND"),
    ("COPY t TO '/tmp/x'", "not COPY"),
    ("SELEC 1", "could not be parsed"),
  ],
)
def test_everything_else_is_refused_with_a_reason(sql, reason):
  message = check_select_only(sql)
  assert message is not None and reason.lower() in message.lower()
