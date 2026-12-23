"""Saved clarifications (T13.5): a question the user already answered is not asked twice.

An append-only JSONL file. Each entry keeps the database, the question the user first asked, the
clarifying question the agent put to them and the answer. Lookup is plain word overlap, the same
idea as the table retriever: no model call, so it is cheap and easy to test.

How the agent uses it:
  before asking   find() a stored clarification for this database whose clarifying question is
                  close to the new one; if there is one, use its answer and skip asking
  at the start    relevant() lists stored answers for questions like this one, to add as evidence

In evaluations the store is left empty or switched off: the stored answers there would be the
benchmark's evidence hints for other questions, which would leak across them.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from analyst.semantic.retrieve import words


@dataclass(frozen=True)
class Clarification:
  db_id: str
  question: str  # what the user first asked
  clarifying_question: str  # what the agent asked back
  answer: str  # what the user said
  created_at: str = ""


def similarity(a: str, b: str) -> float:
  """Jaccard overlap of the content words of two texts, from 0 to 1."""
  left, right = words(a), words(b)
  if not left or not right:
    return 0.0
  return len(left & right) / len(left | right)


class ClarificationStore:
  def __init__(self, path: Path):
    self.path = Path(path)

  def _all(self) -> list[Clarification]:
    if not self.path.exists():
      return []
    lines = self.path.read_text(encoding="utf-8").splitlines()
    return [Clarification(**json.loads(line)) for line in lines if line.strip()]

  def add(self, db_id: str, question: str, clarifying_question: str, answer: str) -> Clarification:
    entry = Clarification(
      db_id,
      question.strip(),
      clarifying_question.strip(),
      answer.strip(),
      datetime.now(UTC).isoformat(timespec="seconds"),
    )
    self.path.parent.mkdir(parents=True, exist_ok=True)
    with self.path.open("a", encoding="utf-8") as f:
      f.write(json.dumps(asdict(entry)) + "\n")
    return entry

  def find(
    self, db_id: str, clarifying_question: str, min_similarity: float = 0.6
  ) -> Clarification | None:
    """The stored clarification whose question is closest to this one, if close enough."""
    best, best_score = None, min_similarity
    for entry in self._all():
      if entry.db_id != db_id:
        continue
      score = similarity(entry.clarifying_question, clarifying_question)
      if score >= best_score:
        best, best_score = entry, score  # a later entry wins a tie: it is more recent
    return best

  def relevant(
    self, db_id: str, question: str, k: int = 3, min_similarity: float = 0.3
  ) -> list[Clarification]:
    """Stored clarifications for similar questions in this database, best match first."""
    scored = [
      (similarity(entry.question, question), entry) for entry in self._all() if entry.db_id == db_id
    ]
    scored = [item for item in scored if item[0] >= min_similarity]
    scored.sort(key=lambda item: -item[0])
    return [entry for _, entry in scored[:k]]
