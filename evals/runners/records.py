"""The per-question eval record (T3.4), stored one JSON object per line (JSONL).

JSONL means a run can append each record as soon as it is scored, so a crash at
question 300 loses nothing, and a rerun can skip the ids already in the file.
Result rows are not stored, only whether they matched.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from analyst.connectors.sql_runner import RunResult
from evals.runners.comparer import compare_results, compare_results_set, is_ordered_query
from evals.runners.loader import Question


@dataclass(frozen=True)
class EvalRecord:
    question_id: int
    db_id: str
    difficulty: str  # kept so reports can break accuracy down by difficulty
    predicted_sql: str
    match: bool  # result equals the gold result under the comparer's rules
    error: str | None  # database error text, None if the query ran
    error_type: str | None  # "timeout" | "syntax" | "readonly_violation" | "db_error"
    latency_s: float  # model call plus SQL run, in seconds
    input_tokens: int  # 0 when no model was called (for example gold-as-prediction)
    output_tokens: int
    # Defaults keep older JSONL files readable. "" means no prompt or model was involved.
    prompt_version: str = ""
    model: str = ""
    # Subsets of input_tokens served from / written to the prompt cache (0 on older runs).
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    # Agent runs only. outcome "" means a single-call run that always answers.
    outcome: str = ""
    confidence: float | None = None
    retries: int = 0
    clarified: bool = False
    # BIRD-style score: rows as sets (order and duplicates ignored). None on older runs.
    set_match: bool | None = None


def make_record(
    question: Question,
    predicted_sql: str,
    pred_result: RunResult,
    gold_rows: list[tuple],
    *,
    model_latency_s: float = 0.0,
    input_tokens: int = 0,
    output_tokens: int = 0,
    prompt_version: str = "",
    model: str = "",
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    outcome: str = "",
    confidence: float | None = None,
    retries: int = 0,
    clarified: bool = False,
) -> EvalRecord:
    """Score one prediction against the gold rows and package the outcome."""
    match = compare_results(
        pred_result.rows,
        gold_rows,
        ordered=is_ordered_query(question.gold_sql),
    )
    return EvalRecord(
        question_id=question.question_id,
        db_id=question.db_id,
        difficulty=question.difficulty,
        predicted_sql=predicted_sql,
        match=match,
        error=pred_result.error,
        error_type=pred_result.error_type,
        latency_s=model_latency_s + pred_result.latency_s,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        prompt_version=prompt_version,
        model=model,
        cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens,
        outcome=outcome,
        confidence=confidence,
        retries=retries,
        clarified=clarified,
        set_match=match or compare_results_set(pred_result.rows, gold_rows),
    )


def append_record(path: Path, record: EvalRecord) -> None:
    """Add one record to the end of a JSONL file, creating the file if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(record)) + "\n")


def read_records(path: Path) -> list[EvalRecord]:
    """Read every record from a JSONL file. A missing key or extra key raises TypeError."""
    with path.open(encoding="utf-8") as f:
        return [EvalRecord(**json.loads(line)) for line in f if line.strip()]
