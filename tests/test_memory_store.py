"""Tests for the saved clarifications (T13.5)."""

from analyst.memory.store import ClarificationStore, similarity


def test_similarity_is_word_overlap():
  assert similarity("Which year do you mean?", "which year do you mean") == 1.0
  assert similarity("Which year?", "Completely different words here") == 0.0
  assert similarity("", "anything") == 0.0
  assert 0 < similarity("Do you mean running loans?", "Do you mean finished loans?") < 1


def test_an_added_clarification_is_found_again_and_survives_a_new_store_object(tmp_path):
  path = tmp_path / "memory" / "clarifications.jsonl"  # the folder is created on the first add
  entry = ClarificationStore(path).add(
    "financial", "How many bad loans?", "Which loan statuses count as bad?", "B and D"
  )
  assert entry.answer == "B and D" and entry.created_at

  found = ClarificationStore(path).find("financial", "Which loan statuses count as bad loans?")
  assert found is not None and found.answer == "B and D"


def test_a_question_is_not_asked_twice_but_another_database_or_topic_does_not_match(tmp_path):
  store = ClarificationStore(tmp_path / "c.jsonl")
  store.add("financial", "q", "Which loan statuses count as bad?", "B and D")
  assert store.find("financial", "Which loan statuses are bad?") is not None
  assert store.find("student_club", "Which loan statuses count as bad?") is None
  assert store.find("financial", "What currency are the amounts in?") is None
  assert ClarificationStore(tmp_path / "missing.jsonl").find("financial", "anything") is None


def test_the_most_recent_answer_wins_a_tie(tmp_path):
  store = ClarificationStore(tmp_path / "c.jsonl")
  store.add("financial", "q", "Which statuses count as bad?", "B")
  store.add("financial", "q", "Which statuses count as bad?", "B and D")
  assert store.find("financial", "Which statuses count as bad?").answer == "B and D"


def test_relevant_lists_clarifications_for_similar_questions_best_first(tmp_path):
  store = ClarificationStore(tmp_path / "c.jsonl")
  store.add("financial", "How many bad loans are there?", "Which statuses?", "B and D")
  store.add("financial", "What is the average loan amount?", "Which currency?", "crowns")
  store.add("student_club", "How many bad loans are there?", "Which statuses?", "other db")
  found = store.relevant("financial", "How many bad loans were granted in 1996?")
  assert [c.answer for c in found] == ["B and D"]
  assert store.relevant("financial", "zebra quantum") == []
  assert len(store.relevant("financial", "loan", k=1, min_similarity=0.0)) == 1
