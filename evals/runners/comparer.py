"""Compare a predicted result with the gold result (T3.3).

Rules:
- Column names are ignored. Column order and count matter (rows are tuples).
- Duplicate rows matter (a multiset, not a set). BIRD's official script uses a set,
  so this is stricter than published numbers.
- Row order matters only when the gold SQL has a top-level ORDER BY.
- int, bool, Decimal and float compare as numbers: 3 == 3.0 == Decimal("3").
- Floats are equal within a small tolerance, because float sums can differ in the
  last digits between runs (gold Q1482 does this).
- Strings and dates compare exactly. NULL equals NULL.

compare_results_set is the BIRD-style score: rows compared as sets, so row order and duplicate
rows are ignored, as in BIRD's official script (set(pred) == set(gold)). The same float tolerance
applies. Reports show both; the strict one stays the headline.
"""

from __future__ import annotations

import math
from collections import Counter
from decimal import Decimal

import sqlglot

REL_TOL = 1e-4
ABS_TOL = 1e-6
# Rows that did not match exactly get a slower pairwise check. Beyond this many,
# the answer is treated as a mismatch instead of doing a huge quadratic search.
MAX_TOLERANT_ROWS = 2000

Row = tuple


def is_ordered_query(sql: str) -> bool:
    """True if the query's outermost SELECT has an ORDER BY (subqueries do not count)."""
    tree = sqlglot.parse_one(sql, dialect="postgres")
    return tree.args.get("order") is not None


def _norm_row(row: tuple) -> Row:
    return tuple(float(v) if isinstance(v, Decimal) else v for v in row)


def _values_close(a: object, b: object) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        both_numbers = isinstance(a, int | float) and isinstance(b, int | float)
        return both_numbers and math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    return a == b


def _rows_close(a: Row, b: Row) -> bool:
    return len(a) == len(b) and all(_values_close(x, y) for x, y in zip(a, b, strict=True))


def compare_results(
    pred_rows: list[tuple] | None,
    gold_rows: list[tuple] | None,
    *,
    ordered: bool,
) -> bool:
    """True if the predicted result matches the gold result under the rules above."""
    if gold_rows is None:
        raise ValueError("gold result is missing; the gold SQL failed to run")
    if pred_rows is None:  # the predicted query errored
        return False
    if len(pred_rows) != len(gold_rows):
        return False

    pred = [_norm_row(r) for r in pred_rows]
    gold = [_norm_row(r) for r in gold_rows]

    if ordered:
        return all(_rows_close(p, g) for p, g in zip(pred, gold, strict=True))

    # Fast path: cancel out rows that match exactly.
    pred_count, gold_count = Counter(pred), Counter(gold)
    left_pred = list((pred_count - gold_count).elements())
    left_gold = list((gold_count - pred_count).elements())
    if not left_pred:
        return True
    if len(left_pred) > MAX_TOLERANT_ROWS:
        return False

    # Slow path: match the leftover rows one by one within the float tolerance.
    for p in left_pred:
        for i, g in enumerate(left_gold):
            if _rows_close(p, g):
                del left_gold[i]
                break
        else:
            return False
    return True


def compare_results_set(pred_rows: list[tuple] | None, gold_rows: list[tuple] | None) -> bool:
    """True if the results are equal as sets of rows (BIRD's official comparison)."""
    if gold_rows is None:
        raise ValueError("gold result is missing; the gold SQL failed to run")
    if pred_rows is None:
        return False
    pred = set(_norm_row(r) for r in pred_rows)
    gold = set(_norm_row(r) for r in gold_rows)
    if pred == gold:
        return True
    if len(pred) != len(gold) or len(pred) > MAX_TOLERANT_ROWS:
        return False
    left_gold = list(gold - pred)
    for p in pred - gold:
        for i, g in enumerate(left_gold):
            if _rows_close(p, g):
                del left_gold[i]
                break
        else:
            return False
    return True
