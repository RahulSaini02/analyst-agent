"""Tests for the rule checks on a result (T12.1, T12.2)."""

from analyst.agents.checks import (
  BIG_RESULT_ROWS,
  check_all_null,
  check_empty,
  check_join_duplication,
  check_null_columns,
  check_row_count,
  run_checks,
)
from analyst.agents.state import Attempt, summarize_rows


def attempt(sql="SELECT 1", rows=None, columns=("a",)):
  rows = [(1,)] if rows is None else rows
  return Attempt(
    number=1,
    sql=sql,
    dry_run_ok=True,
    executed=True,
    result=summarize_rows(rows, list(columns)),
  )


def codes(issues):
  return [i.code for i in issues]


def test_an_empty_result_is_a_hard_rejection_with_advice():
  issue = check_empty(attempt(rows=[]))
  assert issue.code == "empty_result" and issue.severity == "reject"
  assert "filter values" in issue.message
  assert check_empty(attempt()) is None
  assert check_empty(Attempt(number=1, sql="x")) is None  # no result at all: not this check


def test_all_null_results_are_rejected_but_a_partly_null_one_is_not():
  assert check_all_null(attempt(rows=[(None,)])).code == "all_null"
  assert check_all_null(attempt(rows=[(None, None)], columns=("a", "b"))).severity == "reject"
  assert check_all_null(attempt(rows=[(None, 1)], columns=("a", "b"))) is None
  assert check_all_null(attempt(rows=[])) is None  # empty is the other check's job


def test_a_column_that_is_null_everywhere_is_only_a_warning():
  issues = check_null_columns(attempt(rows=[(1, None), (2, None)], columns=("id", "note")))
  assert codes(issues) == ["null_column"] and issues[0].severity == "warn"
  assert "note" in issues[0].message
  assert check_null_columns(attempt(rows=[(None, None)], columns=("a", "b"))) == []
  assert check_null_columns(attempt(rows=[(1, None), (2, 5)], columns=("a", "b"))) == []


def test_big_results_and_many_rows_for_a_single_figure_are_warnings():
  big = attempt(rows=[(i,) for i in range(BIG_RESULT_ROWS + 1)])
  assert "big_result" in codes(check_row_count("List all the loans", big))

  rows = [(i,) for i in range(5)]
  assert "many_rows_for_one_figure" in codes(
    check_row_count("How many loans are there?", attempt(rows=rows))
  )
  # a list or per-group question legitimately returns many rows
  assert check_row_count("How many loans per district?", attempt(rows=rows)) == []
  assert check_row_count("How many loans are there?", attempt(rows=[(5,)])) == []
  two_columns = attempt(rows=[(1, 2), (3, 4)], columns=("a", "b"))
  assert check_row_count("How many loans are there?", two_columns) == []


def test_exact_duplicate_rows_from_a_join_are_flagged():
  sql = "SELECT c.name FROM client c JOIN disp d ON d.client_id = c.client_id"
  issues = check_join_duplication(attempt(sql, rows=[("a",), ("a",), ("b",)], columns=("name",)))
  assert "duplicate_rows" in codes(issues)
  assert "1 of 3 rows" in issues[0].message


def test_distinct_or_group_by_silences_the_duplicate_rows_warning():
  rows = [("a",), ("a",)]
  distinct = "SELECT DISTINCT c.name FROM client c JOIN disp d ON d.client_id = c.client_id"
  grouped = "SELECT c.name FROM client c JOIN disp d ON d.client_id = c.client_id GROUP BY c.name"
  assert check_join_duplication(attempt(distinct, rows=rows, columns=("name",))) == []
  assert check_join_duplication(attempt(grouped, rows=rows, columns=("name",))) == []


def test_no_join_means_no_duplication_warning():
  assert check_join_duplication(attempt("SELECT name FROM client", rows=[("a",), ("a",)])) == []


def test_an_aggregate_over_a_join_without_distinct_is_flagged():
  sql = "SELECT COUNT(*) FROM client c JOIN disp d ON d.client_id = c.client_id"
  assert "aggregate_over_join" in codes(check_join_duplication(attempt(sql)))
  sql_distinct = (
    "SELECT COUNT(DISTINCT c.client_id) FROM client c JOIN disp d ON d.client_id = c.client_id"
  )
  assert check_join_duplication(attempt(sql_distinct)) == []
  assert check_join_duplication(attempt("SELECT COUNT(*) FROM client")) == []


def test_unparseable_sql_gives_no_join_issues_instead_of_crashing():
  assert check_join_duplication(attempt("SELEC JOIN ((")) == []


def test_run_checks_lists_rejections_first_and_covers_a_clean_result():
  empty_join = attempt("SELECT COUNT(*) FROM a JOIN b ON a.id = b.id", rows=[], columns=("c",))
  issues = run_checks("How many?", empty_join)
  assert issues[0].code == "empty_result" and issues[0].severity == "reject"

  clean = attempt("SELECT COUNT(*) FROM a", rows=[(5,)], columns=("c",))
  assert run_checks("How many?", clean) == []
