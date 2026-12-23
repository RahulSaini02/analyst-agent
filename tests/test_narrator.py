"""Tests for the narrator and its number check. Fake model, no network."""

from datetime import date
from decimal import Decimal

from analyst.agents.narrator import (
  allowed_numbers,
  build_narrator_prompt,
  make_narrator,
  template_answer,
  unsupported_numbers,
)
from analyst.llm.client import Completion


class FakeModel:
  def __init__(self, replies):
    self.replies = list(replies)
    self.users = []

  def complete(self, system, user, prefix=""):
    self.users.append(user)
    return Completion(self.replies.pop(0), 300, 40, 0.2, "fake", "end_turn")


ROWS = [("Prague", Decimal("4.2857"), date(2012, 8, 1)), ("Brno", 12, None)]


def test_allowed_numbers_cover_result_question_and_row_count():
  allowed = allowed_numbers("Top 2 cities in 2012?", ROWS, 2)
  for number in (4.2857, 12, 2012, 8, 1, 2):
    assert float(number) in allowed


def test_rounded_and_counted_numbers_pass_invented_ones_fail():
  allowed = allowed_numbers("How many?", ROWS, 2)
  assert unsupported_numbers("About 4.29 in Prague and 12 in Brno.", allowed) == []
  assert unsupported_numbers("Prague has 4.3, the top 3 cities.", allowed) == []
  assert unsupported_numbers("Together that is 16.29.", allowed) == ["16.29"]
  assert unsupported_numbers("Revenue was 1,250 dollars.", allowed) == ["1,250"]


def test_percent_of_a_ratio_is_allowed():
  allowed = allowed_numbers("What share?", [(0.4567,)], 1)
  assert unsupported_numbers("About 45.7% of them.", allowed) == []


def test_narrator_returns_clean_text():
  model = FakeModel(["Prague has the highest value, about 4.29."])
  out = make_narrator(model)("Which city?", "SELECT 1", ["city", "v", "d"], ROWS)
  assert out.text == "Prague has the highest value, about 4.29."
  assert out.fallback is False and len(out.usage) == 1
  assert "<question>Which city?</question>" in model.users[0]


def test_narrator_retries_then_falls_back_on_invented_numbers():
  model = FakeModel(["The total is 99.5.", "The total is 77.1."])
  out = make_narrator(model)("Total?", "SELECT 1", ["c"], [(5,)])
  assert out.fallback is True and out.text == "The answer is 5."
  assert out.blocked == ["77.1"]
  assert "not in the result: 99.5" in model.users[1]


def test_narrator_fixes_itself_on_the_second_try():
  model = FakeModel(["The total is 99.5.", "The total is 5."])
  out = make_narrator(model)("Total?", "SELECT 1", ["c"], [(5,)])
  assert out.text == "The total is 5." and out.fallback is False and len(out.usage) == 2


def test_prompt_marks_low_confidence_and_cuts_rows():
  rows = [(i,) for i in range(50)]
  prompt = build_narrator_prompt("q", "SELECT", ["n"], rows, 50, confidence=0.4, notes=["x"])
  assert '"rows_shown": 20' in prompt and '"row_count": 50' in prompt
  assert "<confidence>low (0.40)</confidence>" in prompt and "- x" in prompt


def test_template_answers():
  assert template_answer(["c"], [], 0) == "No matching records were found."
  assert template_answer(["c"], [(3,)], 1) == "The answer is 3."
  assert template_answer(["a", "b"], [(1, "x")], 1) == "The query returned one row (a: 1, b: x)."
  assert "40 rows" in template_answer(["a"], [(1,)] * 40, 40)


def test_constants_from_the_sql_are_allowed():
  allowed = allowed_numbers("How many?", [(7,)], 1, "SELECT COUNT(*) FROM lab WHERE cre >= 1.5")
  assert unsupported_numbers("7 patients had creatinine of 1.5 or more.", allowed) == []
  assert unsupported_numbers("7 patients, about 2.5 each.", allowed) == ["2.5"]
