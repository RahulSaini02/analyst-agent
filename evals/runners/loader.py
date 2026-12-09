import json
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PATH = Path(__file__).parents[2] / "data/minidev/MINIDEV/mini_dev_postgresql.json"
UNSTABLE_GOLD_PATH = Path(__file__).parents[2] / "evals/datasets/unstable_gold.json"


@dataclass(frozen=True)
class Question:
    question_id: int
    db_id: str
    question: str
    evidence: str
    gold_sql: str
    difficulty: str


def load_questions(path: Path = DEFAULT_PATH) -> list[Question]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    return [
        Question(
            question_id=r["question_id"],
            db_id=r["db_id"],
            question=r["question"],
            evidence=r["evidence"],
            gold_sql=r["SQL"],
            difficulty=r["difficulty"],
        )
        for r in rows
    ]


def load_unstable_ids(path: Path = UNSTABLE_GOLD_PATH) -> set[int]:
    """Ids of gold queries whose own result changes between runs; excluded from scoring."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {item["question_id"] for item in payload["unstable"]}
