"""The scoring loop (T3.6): predict, run, compare, record.

The predictor and the SQL runner are passed in, so tests run offline with fakes and later
conditions (A to E) only swap the predictor.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

from analyst.connectors.sql_runner import RunResult
from analyst.llm.types import Prediction
from evals.runners.loader import Question
from evals.runners.records import append_record, make_record, read_records

Predictor = Callable[[Question], Prediction]
SqlRunner = Callable[[str], RunResult]


def gold_predictor(question: Question) -> Prediction:
    """Predict the gold SQL itself. Scoring this must give 100%; it tests the harness."""
    return Prediction(sql=question.gold_sql)


@dataclass(frozen=True)
class RunSummary:
    scored: int
    matched: int
    excluded: int  # skipped because the gold result is unstable between runs
    resumed: int  # skipped because the output file already had a record for them

    @property
    def accuracy(self) -> float:
        return self.matched / self.scored if self.scored else 0.0


def run_eval(
    questions: list[Question],
    predict: Predictor,
    run: SqlRunner,
    out_path: Path,
    excluded_ids: Collection[int] = frozenset(),
) -> RunSummary:
    """Score every question and append one record each to out_path (JSONL).

    Questions already in out_path are skipped, so an interrupted run can be restarted.
    The summary covers every record in the file, including earlier runs of the same file.
    """
    done = {r.question_id for r in read_records(out_path)} if out_path.exists() else set()
    excluded = resumed = 0

    for q in questions:
        if q.question_id in excluded_ids:
            excluded += 1
            continue
        if q.question_id in done:
            resumed += 1
            continue

        gold = run(q.gold_sql)
        if gold.rows is None:
            raise RuntimeError(
                f"gold SQL failed for Q{q.question_id}: {gold.error_type}: {gold.error}"
            )

        prediction = predict(q)
        if prediction.sql.strip():
            pred_result = run(prediction.sql)
        else:  # the agent abstained or asked: no SQL to run, and it counts as a miss
            pred_result = RunResult(None, "no SQL produced", "abstained", 0.0)
        record = make_record(
            q,
            prediction.sql,
            pred_result,
            gold.rows,
            model_latency_s=prediction.model_latency_s,
            input_tokens=prediction.input_tokens,
            output_tokens=prediction.output_tokens,
            prompt_version=prediction.prompt_version,
            model=prediction.model,
            cache_read_tokens=prediction.cache_read_tokens,
            cache_write_tokens=prediction.cache_write_tokens,
            outcome=prediction.outcome,
            confidence=prediction.confidence,
            retries=prediction.retries,
            clarified=prediction.clarified,
        )
        append_record(out_path, record)

    records = read_records(out_path) if out_path.exists() else []
    return RunSummary(
        scored=len(records),
        matched=sum(r.match for r in records),
        excluded=excluded,
        resumed=resumed,
    )
