import pytest

from analyst.connectors.sql_runner import RunResult
from evals.runners.harness import Prediction, gold_predictor, run_eval
from evals.runners.loader import Question
from evals.runners.records import read_records

DATA = {
    "SELECT 1": [(1,)],
    "SELECT 2": [(2,)],
    "SELECT 3": [(3,)],
}


def fake_run(sql: str) -> RunResult:
    if sql in DATA:
        return RunResult(rows=DATA[sql], error=None, error_type=None, latency_s=0.01)
    return RunResult(rows=None, error=f"no such query: {sql}", error_type="syntax", latency_s=0.0)


def q(qid: int, sql: str) -> Question:
    return Question(qid, "toy", "q?", "", sql, "simple")


QUESTIONS = [q(1, "SELECT 1"), q(2, "SELECT 2"), q(3, "SELECT 3")]


def test_gold_as_prediction_scores_100_percent(tmp_path):
    out = tmp_path / "gold.jsonl"
    summary = run_eval(QUESTIONS, gold_predictor, fake_run, out)
    assert (summary.scored, summary.matched, summary.accuracy) == (3, 3, 1.0)
    assert all(r.match for r in read_records(out))


def test_wrong_and_failing_predictions_are_recorded_as_misses(tmp_path):
    answers = {1: "SELECT 2", 2: "SELEC 2", 3: "SELECT 3"}  # wrong rows, bad SQL, correct
    out = tmp_path / "pred.jsonl"
    summary = run_eval(QUESTIONS, lambda x: Prediction(answers[x.question_id]), fake_run, out)
    by_id = {r.question_id: r for r in read_records(out)}
    assert (summary.scored, summary.matched) == (3, 1)
    assert by_id[1].match is False and by_id[1].error is None
    assert by_id[2].match is False and by_id[2].error_type == "syntax"
    assert by_id[3].match is True


def test_excluded_ids_are_skipped_and_counted(tmp_path):
    out = tmp_path / "gold.jsonl"
    summary = run_eval(QUESTIONS, gold_predictor, fake_run, out, excluded_ids={2})
    assert (summary.scored, summary.excluded) == (2, 1)
    assert {r.question_id for r in read_records(out)} == {1, 3}


def test_rerun_resumes_without_duplicating_records(tmp_path):
    out = tmp_path / "gold.jsonl"
    run_eval(QUESTIONS[:2], gold_predictor, fake_run, out)  # pretend it crashed after two
    summary = run_eval(QUESTIONS, gold_predictor, fake_run, out)
    assert summary.resumed == 2
    assert summary.scored == 3
    assert len(read_records(out)) == 3


def test_failing_gold_sql_stops_the_run(tmp_path):
    with pytest.raises(RuntimeError, match="Q9"):
        run_eval([q(9, "SELECT nonsense")], gold_predictor, fake_run, tmp_path / "x.jsonl")


def test_model_metadata_is_stored(tmp_path):
    out = tmp_path / "m.jsonl"

    def predict(x: Question) -> Prediction:
        return Prediction(x.gold_sql, model_latency_s=2.0, input_tokens=50, output_tokens=7)

    run_eval(QUESTIONS[:1], predict, fake_run, out)
    rec = read_records(out)[0]
    assert (rec.input_tokens, rec.output_tokens) == (50, 7)
    assert rec.latency_s == pytest.approx(2.01)
