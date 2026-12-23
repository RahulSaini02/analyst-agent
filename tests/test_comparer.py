from datetime import date
from decimal import Decimal

import pytest

from evals.runners.comparer import (
    MAX_TOLERANT_ROWS,
    compare_results,
    compare_results_set,
    is_ordered_query,
)


def test_identical_rows_match():
    assert compare_results([(1, "a")], [(1, "a")], ordered=False)


def test_order_ignored_when_unordered():
    assert compare_results([(2,), (1,)], [(1,), (2,)], ordered=False)


def test_order_matters_when_ordered():
    assert not compare_results([(2,), (1,)], [(1,), (2,)], ordered=True)
    assert compare_results([(1,), (2,)], [(1,), (2,)], ordered=True)


def test_duplicates_matter():
    assert not compare_results([(1,), (1,), (2,)], [(1,), (2,), (2,)], ordered=False)
    assert not compare_results([(1,), (1,)], [(1,)], ordered=False)


def test_different_values_fail():
    assert not compare_results([(1, "a")], [(1, "b")], ordered=False)


def test_column_order_matters():
    assert not compare_results([("a", 1)], [(1, "a")], ordered=False)


def test_column_count_matters():
    assert not compare_results([(1, 2)], [(1,)], ordered=False)


def test_int_float_decimal_are_numerically_equal():
    assert compare_results([(3,)], [(3.0,)], ordered=False)
    assert compare_results([(Decimal("3.00"),)], [(3,)], ordered=False)
    assert compare_results([(True,)], [(1,)], ordered=False)


def test_tiny_float_noise_is_tolerated():
    # gold Q1482 varies like this between runs
    assert compare_results([(545.4069,)], [(545.4073,)], ordered=False)
    assert compare_results([(545.4069,)], [(545.4073,)], ordered=True)


def test_real_float_difference_fails():
    assert not compare_results([(0.1234,)], [(0.1250,)], ordered=False)


def test_rounded_prediction_fails():
    # strict on purpose: ROUND(x, 2) against an unrounded gold value is a different answer
    assert not compare_results([(0.33,)], [(1 / 3,)], ordered=False)


def test_float_tolerance_works_with_unordered_leftovers():
    pred = [(1.00001, "a"), (2.0, "b")]
    gold = [(2.0, "b"), (1.0, "a")]
    assert compare_results(pred, gold, ordered=False)


def test_null_equals_null_but_not_zero_or_empty():
    assert compare_results([(None,)], [(None,)], ordered=False)
    assert not compare_results([(None,)], [(0,)], ordered=False)
    assert not compare_results([(None,)], [("",)], ordered=False)


def test_strings_are_case_sensitive():
    assert not compare_results([("Abc",)], [("abc",)], ordered=False)


def test_dates_compare_exactly():
    assert compare_results([(date(2012, 1, 1),)], [(date(2012, 1, 1),)], ordered=False)
    assert not compare_results([(date(2012, 1, 2),)], [(date(2012, 1, 1),)], ordered=False)


def test_empty_results_match():
    assert compare_results([], [], ordered=False)
    assert not compare_results([], [(1,)], ordered=False)


def test_failed_prediction_never_matches():
    assert not compare_results(None, [(1,)], ordered=False)
    assert not compare_results(None, [], ordered=False)


def test_missing_gold_raises():
    with pytest.raises(ValueError):
        compare_results([(1,)], None, ordered=False)


def test_huge_inexact_mismatch_is_rejected_quickly():
    n = MAX_TOLERANT_ROWS + 1
    pred = [(float(i) + 0.5,) for i in range(n)]
    gold = [(float(i),) for i in range(n)]
    assert not compare_results(pred, gold, ordered=False)


def test_is_ordered_query_top_level_only():
    assert is_ordered_query("SELECT a FROM t ORDER BY a DESC NULLS LAST LIMIT 1")
    assert not is_ordered_query("SELECT a FROM t")
    assert not is_ordered_query("SELECT a FROM (SELECT a FROM t ORDER BY a LIMIT 5) AS s")
    assert not is_ordered_query("SELECT a FROM t WHERE a IN (SELECT a FROM u ORDER BY a)")


def test_set_comparison_ignores_order_and_duplicates():
    assert compare_results_set([(2,), (1,), (1,)], [(1,), (2,)])
    assert not compare_results([(2,), (1,), (1,)], [(1,), (2,)], ordered=False)


def test_set_comparison_keeps_columns_and_float_tolerance():
    assert compare_results_set([(Decimal("1.5"), "a")], [(1.5000001, "a")])
    assert not compare_results_set([("a", 1)], [(1, "a")])  # column order still matters
    assert not compare_results_set([(1,)], [(2,)])
    assert not compare_results_set(None, [(1,)])
    with pytest.raises(ValueError):
        compare_results_set([(1,)], None)
