import pytest

from analyst.connectors.sql_runner import RunResult
from evals.runners.loader import Question
from evals.runners.records import EvalRecord, append_record, make_record, read_records


def _question(gold_sql: str = "SELECT a FROM t") -> Question:
    return Question(
        question_id=42,
        db_id="toy",
        question="q?",
        evidence="",
        gold_sql=gold_sql,
        difficulty="simple",
    )


def _ok(rows, latency=0.5) -> RunResult:
    return RunResult(rows=rows, error=None, error_type=None, latency_s=latency)


def test_matching_prediction():
    rec = make_record(_question(), "SELECT a FROM t", _ok([(1,), (2,)]), [(2,), (1,)])
    assert rec.match is True
    assert rec.error is None and rec.error_type is None
    assert (rec.question_id, rec.db_id, rec.difficulty) == (42, "toy", "simple")


def test_wrong_prediction():
    rec = make_record(_question(), "SELECT b FROM t", _ok([(9,)]), [(1,)])
    assert rec.match is False
    assert rec.error is None


def test_failed_prediction_keeps_error_and_does_not_match():
    failed = RunResult(rows=None, error="syntax error", error_type="syntax", latency_s=0.01)
    rec = make_record(_question(), "SELEC 1", failed, [(1,)])
    assert rec.match is False
    assert rec.error == "syntax error"
    assert rec.error_type == "syntax"


def test_order_matters_only_when_gold_has_order_by():
    pred, gold = _ok([(2,), (1,)]), [(1,), (2,)]
    assert make_record(_question("SELECT a FROM t"), "x", pred, gold).match is True
    ordered_gold = _question("SELECT a FROM t ORDER BY a")
    assert make_record(ordered_gold, "x", pred, gold).match is False


def test_latency_adds_model_and_sql_time():
    rec = make_record(
        _question(), "x", _ok([(1,)], latency=0.5), [(1,)], model_latency_s=1.25,
        input_tokens=100, output_tokens=20,
    )  # fmt: skip
    assert rec.latency_s == pytest.approx(1.75)
    assert (rec.input_tokens, rec.output_tokens) == (100, 20)


def test_tokens_default_to_zero():
    rec = make_record(_question(), "x", _ok([(1,)]), [(1,)])
    assert (rec.input_tokens, rec.output_tokens) == (0, 0)


def test_jsonl_roundtrip_and_append(tmp_path):
    path = tmp_path / "runs" / "gold.jsonl"  # parent folder does not exist yet
    a = make_record(_question(), "SELECT a FROM t", _ok([(1,)]), [(1,)])
    b = make_record(_question(), "SELEC 1", RunResult(None, "boom", "syntax", 0.1), [(1,)])
    append_record(path, a)
    append_record(path, b)
    assert len(path.read_text().splitlines()) == 2  # one record per line
    assert read_records(path) == [a, b]


def test_read_rejects_unknown_fields(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"question_id": 1, "surprise": true}\n', encoding="utf-8")
    with pytest.raises(TypeError):
        read_records(path)


def test_record_is_immutable():
    rec = EvalRecord(1, "toy", "simple", "x", True, None, None, 0.1, 0, 0)
    with pytest.raises(AttributeError):
        rec.match = False  # type: ignore[misc]
