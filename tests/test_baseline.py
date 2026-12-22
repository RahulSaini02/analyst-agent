# Tests for src/analyst/llm/baseline.py. All offline, no API key needed.

# test_load_system_prompt_returns_text
#   The prompt is non-empty and mentions "postgres".

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from analyst.llm.baseline import (
  CONDITIONS,
  build_user_message,
  extract_sql,
  load_system_prompt,
  make_single_call_predictor,
)
from analyst.llm.client import Completion


def test_load_system_prompt_returns_text():
  prompt = load_system_prompt(CONDITIONS["baseline_a"].prompt_version)
  assert prompt
  assert "postgres" in prompt.lower()


# test_load_system_prompt_unknown_version_raises
#   An unknown version name raises an error (pick the exception type you raise).


def test_load_system_prompt_unknown_version_raises():
  with pytest.raises(FileNotFoundError):
    load_system_prompt("unknown-version")


# test_build_user_message_contains_question_and_schema
#   Both strings appear, and the question comes before the schema.
def test_build_user_message_contains_question_and_schema():
  question = "What is the answer?"
  schema = "CREATE TABLE t (id INT);"
  message = build_user_message(question, schema)
  assert question in message
  assert schema in message
  assert message.index(question) < message.index(schema)


# test_build_user_message_has_no_evidence
#   Condition A guard: nothing but the question and schema is in the message.
def test_build_user_message_has_no_evidence():
  question = "What is the answer?"
  schema = "CREATE TABLE t (id INT);"
  message = build_user_message(question, schema)
  assert message.startswith("<question>")
  assert message.endswith("</schema>")


def test_extract_sql_plain():
  assert extract_sql("  SELECT 1;  ") == "SELECT 1;"


def test_extract_sql_fenced_no_language():
  assert extract_sql("```\nSELECT 1;\n```") == "SELECT 1;"


def test_extract_sql_text_around_fence():
  assert extract_sql("Here you go:\n```sql\nSELECT 1;\n```\nDone.") == "SELECT 1;"


def test_extract_sql_empty():
  assert extract_sql("") == ""


def test_extract_sql_fenced_sql():
  text = "```sql\nSELECT 1;\n```"  # arrange: what the model might send back

  result = extract_sql(text)  # act

  assert result == "SELECT 1;"  # assert: fence and language tag are gone


def test_extract_sql_fenced_postgresql_tag():
  assert extract_sql("```postgresql\nSELECT 1;\n```") == "SELECT 1;"
  assert extract_sql("```SQL\nSELECT 1;\n```") == "SELECT 1;"


def test_user_message_with_evidence_adds_block_and_no_trailing_newline():
  message = build_user_message("Q?", "S", "hint text")
  assert (
    message == "<question>Q?</question>\n\n<schema>S</schema>\n\n<evidence>hint text</evidence>"
  )


def test_user_message_blank_evidence_is_same_as_none():
  assert build_user_message("Q?", "S", "   ") == build_user_message("Q?", "S")


def test_conditions_a_and_b_differ_only_in_evidence():
  a, b = CONDITIONS["baseline_a"], CONDITIONS["baseline_b"]
  assert a.prompt_version == b.prompt_version
  assert (a.use_evidence, b.use_evidence) == (False, True)


class FakeClient:
  def __init__(self):
    self.calls = []

  def complete(self, system, user):
    self.calls.append((system, user))
    return Completion("```sql\nSELECT 1;\n```", 10, 3, 0.5, "fake-model")


def _predict(condition_name):
  client = FakeClient()
  q = SimpleNamespace(db_id="toy", question="How many?", evidence="count = rows")
  with patch("analyst.llm.baseline.schema_text", return_value="CREATE TABLE t (id int);"):
    predictor = make_single_call_predictor(client, None, CONDITIONS[condition_name])
    prediction = predictor(q)
  return client, prediction


def test_predictor_a_sends_no_evidence():
  client, prediction = _predict("baseline_a")
  assert "<evidence>" not in client.calls[0][1]
  assert prediction.sql == "SELECT 1;"
  assert prediction.prompt_version == "baseline_a_v2"
  assert (prediction.model, prediction.input_tokens, prediction.output_tokens) == (
    "fake-model",
    10,
    3,
  )


def test_predictor_b_sends_evidence():
  client, prediction = _predict("baseline_b")
  assert "<evidence>count = rows</evidence>" in client.calls[0][1]
  assert prediction.prompt_version == "baseline_a_v2"


def test_run_name_includes_prompt_number():
  assert CONDITIONS["baseline_a"].run_name == "baseline_a_v2"
  assert CONDITIONS["baseline_b"].run_name == "baseline_b_v2"


# Condition C: A plus the semantic layer, no evidence hint.


def test_condition_c_uses_c_prompt_and_layer_without_evidence():
  c = CONDITIONS["baseline_c"]
  assert c.prompt_version == "baseline_c_v1"
  assert (c.use_evidence, c.use_layer) == (False, True)
  assert c.run_name == "baseline_c_v1"


def test_condition_c2_is_c_plus_evidence_with_same_prompt():
  c, c2 = CONDITIONS["baseline_c"], CONDITIONS["baseline_c2"]
  assert c2.prompt_version == c.prompt_version == "baseline_c_v1"
  assert (c2.use_evidence, c2.use_layer) == (True, True)
  assert c2.run_name == "baseline_c2_v1"


def test_predictor_c2_sends_evidence_then_layer():
  q = SimpleNamespace(db_id="toy", question="How many?", evidence="count = rows")
  with (
    patch("analyst.llm.baseline.schema_text", return_value="S"),
    patch("analyst.llm.baseline.render_layer", return_value="TABLE t: demo"),
  ):
    client = FakeClient()
    make_single_call_predictor(client, None, CONDITIONS["baseline_c2"])(q)
  user = client.calls[0][1]
  assert user.index("<schema>") < user.index("<evidence>") < user.index("<semantic_layer>")
  assert "count = rows" in user


def test_conditions_a_and_b_do_not_use_layer():
  assert not CONDITIONS["baseline_a"].use_layer
  assert not CONDITIONS["baseline_b"].use_layer


def test_condition_c_prompt_loads_and_mentions_semantic_layer():
  prompt = load_system_prompt(CONDITIONS["baseline_c"].prompt_version)
  assert "postgres" in prompt.lower()
  assert "semantic layer" in prompt.lower()


def test_user_message_with_layer_orders_blocks():
  message = build_user_message("Q?", "S", "hint", "TABLE t: x")
  assert message == (
    "<question>Q?</question>\n\n<schema>S</schema>\n\n"
    "<evidence>hint</evidence>\n\n<semantic_layer>TABLE t: x</semantic_layer>"
  )


def test_user_message_layer_without_evidence():
  message = build_user_message("Q?", "S", "", "TABLE t: x")
  assert "<evidence>" not in message
  assert message.endswith("<semantic_layer>TABLE t: x</semantic_layer>")


def test_user_message_blank_layer_is_same_as_none():
  assert build_user_message("Q?", "S", "hint", "  \n") == build_user_message("Q?", "S", "hint")


def _predict_c(questions):
  client = FakeClient()
  with (
    patch("analyst.llm.baseline.schema_text", return_value="CREATE TABLE t (id int);"),
    patch("analyst.llm.baseline.render_layer", return_value="TABLE t: demo") as render,
  ):
    predictor = make_single_call_predictor(client, None, CONDITIONS["baseline_c"])
    predictions = [predictor(q) for q in questions]
  return client, predictions, render


def test_predictor_c_sends_layer_and_no_evidence():
  q = SimpleNamespace(db_id="toy", question="How many?", evidence="count = rows")
  client, (prediction,), render = _predict_c([q])
  user = client.calls[0][1]
  assert "<evidence>" not in user
  assert "count = rows" not in user
  assert "<semantic_layer>TABLE t: demo</semantic_layer>" in user
  assert user.index("<schema>") < user.index("<semantic_layer>")
  assert prediction.sql == "SELECT 1;"
  assert prediction.prompt_version == "baseline_c_v1"
  render.assert_called_once_with("toy")


def test_predictor_c_renders_layer_once_per_database():
  q1 = SimpleNamespace(db_id="toy", question="One?", evidence="")
  q2 = SimpleNamespace(db_id="toy", question="Two?", evidence="")
  q3 = SimpleNamespace(db_id="other", question="Three?", evidence="")
  _, _, render = _predict_c([q1, q2, q3])
  assert [c.args for c in render.call_args_list] == [("toy",), ("other",)]


def test_predictor_c_missing_layer_raises():
  q = SimpleNamespace(db_id="nolayer", question="Q?", evidence="")
  with (
    patch("analyst.llm.baseline.schema_text", return_value="S"),
    patch("analyst.llm.baseline.render_layer", side_effect=FileNotFoundError("no layer")),
  ):
    predictor = make_single_call_predictor(FakeClient(), None, CONDITIONS["baseline_c"])
    with pytest.raises(FileNotFoundError):
      predictor(q)


@pytest.mark.parametrize("name", ["baseline_a", "baseline_b"])
def test_predictor_a_and_b_never_render_the_layer(name):
  client = FakeClient()
  q = SimpleNamespace(db_id="toy", question="How many?", evidence="hint")
  with (
    patch("analyst.llm.baseline.schema_text", return_value="S"),
    patch("analyst.llm.baseline.render_layer", side_effect=AssertionError("layer used")),
  ):
    make_single_call_predictor(client, None, CONDITIONS[name])(q)
  assert "<semantic_layer>" not in client.calls[0][1]
