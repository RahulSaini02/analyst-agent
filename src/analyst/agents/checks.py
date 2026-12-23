"""Rule checks on a query result (T12.1, T12.2): cheap, deterministic, no model call.

Each check returns an Issue. A "reject" issue is clear enough to send the SQL writer back without
asking a model: the gold results for the tuning questions are never empty, so an empty result is
almost always a wrong filter, join or value spelling. A "warn" issue is only a hint: it goes to
the model critic, which decides whether it matters.

The join-duplication check (T12.2) looks for exact duplicate rows in a result that came from a
join with no DISTINCT or GROUP BY, which is the usual sign of a one-to-many join multiplying rows,
and for an aggregate over a join with no DISTINCT.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from analyst.agents.state import Attempt

BIG_RESULT_ROWS = 1000
_SINGLE_VALUE_WORDS = re.compile(
  r"\b(how many|count|number of|percentage|percent|ratio|average|total|sum of|what is the (max|min)"
  r"imum)\b",
  re.IGNORECASE,
)
_LIST_WORDS = re.compile(r"\b(each|per|by|every|list|which|top|rank|all)\b", re.IGNORECASE)
_AGGREGATES = (exp.Count, exp.Sum, exp.Avg)


@dataclass(frozen=True)
class Issue:
  code: str
  severity: Literal["reject", "warn"]
  message: str


def _parse(sql: str) -> exp.Expression | None:
  try:
    return sqlglot.parse_one(sql, read="postgres")
  except SqlglotError:
    return None


def check_empty(attempt: Attempt) -> Issue | None:
  result = attempt.result
  if result is not None and result.row_count == 0:
    return Issue(
      "empty_result",
      "reject",
      "The query returned no rows. Check the filter values against how they are stored "
      "(the layer notes give the exact spellings), the join conditions, and whether a column "
      "uses a placeholder.",
    )
  return None


def check_all_null(attempt: Attempt) -> Issue | None:
  result = attempt.result
  if result is None or result.row_count == 0 or not result.null_counts:
    return None
  if all(n == result.row_count for n in result.null_counts):
    return Issue(
      "all_null",
      "reject",
      "Every value in the result is NULL. An aggregate over no matching rows gives NULL: the "
      "filter or join probably matches nothing.",
    )
  return None


def check_null_columns(attempt: Attempt) -> list[Issue]:
  result = attempt.result
  if result is None or result.row_count == 0:
    return []
  names = result.columns or [f"column {i + 1}" for i in range(len(result.null_counts))]
  empty = [n for n, c in zip(names, result.null_counts, strict=False) if c == result.row_count]
  if empty and len(empty) < len(result.null_counts):
    return [
      Issue(
        "null_column",
        "warn",
        f"Column(s) {', '.join(empty)} are NULL in every row. Check that the right column is used.",
      )
    ]
  return []


def check_row_count(question: str, attempt: Attempt) -> list[Issue]:
  result = attempt.result
  if result is None:
    return []
  issues = []
  if result.row_count > BIG_RESULT_ROWS:
    issues.append(
      Issue(
        "big_result",
        "warn",
        f"The query returned {result.row_count:,} rows. Check whether the question asks for a "
        "list this long or for a single figure.",
      )
    )
  one_column = len(result.columns or result.null_counts) == 1
  if (
    result.row_count > 1
    and one_column
    and _SINGLE_VALUE_WORDS.search(question)
    and not _LIST_WORDS.search(question)
  ):
    issues.append(
      Issue(
        "many_rows_for_one_figure",
        "warn",
        f"The question reads like it wants one figure, but the result has {result.row_count} rows.",
      )
    )
  return issues


def check_join_duplication(attempt: Attempt) -> list[Issue]:
  """Duplicate rows from a join, and aggregates over a join that may count rows twice."""
  tree = _parse(attempt.sql)
  if tree is None or not isinstance(tree, exp.Select) or tree.find(exp.Join) is None:
    return []
  has_distinct = bool(tree.args.get("distinct")) or tree.find(exp.Distinct) is not None
  has_group = tree.args.get("group") is not None
  issues = []
  result = attempt.result
  if result is not None and result.duplicate_rows > 0 and not has_distinct and not has_group:
    issues.append(
      Issue(
        "duplicate_rows",
        "warn",
        f"{result.duplicate_rows} of {result.row_count} rows are exact duplicates and the query "
        "joins tables without DISTINCT or GROUP BY. A one-to-many join may be repeating rows: "
        "check the join keys and the layer notes about joins.",
      )
    )
  aggregates = [a for a in tree.find_all(*_AGGREGATES) if not a.find(exp.Distinct)]
  if aggregates and not has_distinct and not has_group and result is not None:
    issues.append(
      Issue(
        "aggregate_over_join",
        "warn",
        "An aggregate (COUNT, SUM or AVG) runs over joined tables without DISTINCT. If a join is "
        "one-to-many, the same row is counted more than once: check that the counted rows are "
        "the ones the question asks about.",
      )
    )
  return issues


def run_checks(question: str, attempt: Attempt) -> list[Issue]:
  """All rule checks for one executed attempt, rejections first."""
  issues: list[Issue] = []
  for found in (check_empty(attempt), check_all_null(attempt)):
    if found is not None:
      issues.append(found)
  issues += check_null_columns(attempt)
  issues += check_row_count(question, attempt)
  issues += check_join_duplication(attempt)
  return sorted(issues, key=lambda i: i.severity != "reject")
