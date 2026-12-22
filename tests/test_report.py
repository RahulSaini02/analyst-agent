from dataclasses import replace

import pytest

from evals.runners.records import EvalRecord
from evals.runners.report import (
    Prices,
    build_comparison,
    build_report,
    group_stats,
    mcnemar_exact_p,
    paired_stats,
    percentile,
    split_records,
    wilson_interval,
)
from evals.runners.split import Split


def rec(qid, db, match, difficulty="simple", error_type=None, lat=1.0, tin=100, tout=10):
    return EvalRecord(
        question_id=qid,
        db_id=db,
        difficulty=difficulty,
        predicted_sql="SELECT 1 SECRET_HELDOUT_SQL" if db == "h" else "SELECT 1",
        match=match,
        error="boom" if error_type else None,
        error_type=error_type,
        latency_s=lat,
        input_tokens=tin,
        output_tokens=tout,
        prompt_version="p1",
        model="m1",
    )


SPLIT = Split(seed=1, tuning=("t",), held_out=("h",))


def test_wilson_edges():
    assert wilson_interval(0, 0) == (0.0, 0.0)
    lo, hi = wilson_interval(10, 10)
    assert hi == 1.0 and 0.65 < lo < 0.75
    lo, hi = wilson_interval(50, 100)
    assert lo == pytest.approx(0.404, abs=0.01) and hi == pytest.approx(0.596, abs=0.01)


def test_percentile_nearest_rank():
    assert percentile([], 50) == 0.0
    assert percentile([1, 2, 3, 4], 50) == 2
    assert percentile([1, 2, 3, 4], 95) == 4


def test_group_stats_and_cost():
    s = group_stats([rec(1, "t", True), rec(2, "t", False, error_type="syntax", lat=3.0)])
    assert (s.n, s.matched, s.errored) == (2, 1, 1)
    assert s.accuracy == 0.5 and s.latency_mean == 2.0
    assert s.cost(None) is None
    assert s.cost(Prices(1.0, 5.0)) == pytest.approx((200 * 1 + 20 * 5) / 1e6)


def test_split_records_unknown_db_raises():
    with pytest.raises(KeyError):
        split_records([rec(1, "zzz", True)], SPLIT)


def test_report_separates_splits_and_hides_heldout_details():
    records = [rec(1, "t", True), rec(2, "t", False), rec(3, "h", False)]
    text = build_report(records, SPLIT, condition="x")
    assert "| tuning | 2 |" in text and "| held-out | 1 |" in text
    assert "SECRET_HELDOUT_SQL" not in text and "boom" not in text
    assert "n/a" in text


# ---- paired comparison (T5.3) ----


def test_mcnemar_exact_p_known_values():
    assert mcnemar_exact_p(0, 0) == 1.0
    assert mcnemar_exact_p(5, 5) == 1.0
    assert mcnemar_exact_p(0, 10) == pytest.approx(2 / 1024)


def test_paired_stats_counts_and_ignores_unpaired():
    a = [
        rec(1, "t", True),
        rec(2, "t", True),
        rec(3, "t", False),
        rec(4, "t", False),
        rec(9, "t", True),
    ]
    b = [rec(1, "t", True), rec(2, "t", False), rec(3, "t", True), rec(4, "t", False)]
    p = paired_stats(a, b)
    assert (p.n, p.both, p.only_a, p.only_b, p.neither) == (4, 1, 1, 1, 1)
    assert p.diff == 0.0


def test_paired_diff_and_ci_when_b_clearly_better():
    a = [rec(i, "t", False) for i in range(40)]
    b = [rec(i, "t", i < 30) for i in range(40)]
    p = paired_stats(a, b)
    assert p.diff == pytest.approx(0.75)
    lo, hi = p.diff_ci
    assert lo < 0.75 < hi
    assert lo > 0
    assert p.p_value < 0.001


def test_comparison_report_has_splits_and_hides_heldout_details():
    split = Split(seed=1, tuning=("t",), held_out=("h",))
    a = [rec(1, "t", False), rec(2, "t", True), rec(3, "h", False), rec(4, "h", True)]
    b = [rec(1, "t", True), rec(2, "t", True), rec(3, "h", True), rec(4, "h", True)]
    text = build_comparison(a, b, split, a_name="run_a", b_name="run_b", prices=Prices(2, 10))
    assert "# Comparison: run_a vs run_b" in text
    assert "| tuning | 2 |" in text and "| held-out | 2 |" in text and "| all | 4 |" in text
    assert "SECRET_HELDOUT_SQL" not in text
    assert "$" in text  # cost shown when prices are given


def test_cost_prices_cache_tokens_separately_and_never_guesses():
    r = rec(1, "t", True)
    r = replace(
        r, input_tokens=1000, output_tokens=100, cache_read_tokens=700, cache_write_tokens=200
    )
    s = group_stats([r])
    full = Prices(1.0, 5.0, cache_write_per_m=1.25, cache_read_per_m=0.1)
    # 100 uncached at 1.0, 200 written at 1.25, 700 read at 0.1, 100 output at 5.0
    assert s.cost(full) == pytest.approx((100 * 1.0 + 200 * 1.25 + 700 * 0.1 + 100 * 5.0) / 1e6)
    assert s.cost(Prices(1.0, 5.0)) is None  # cache prices missing: n/a, not a guess
