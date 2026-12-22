# Tests for src/analyst/llm/baseline.py. All offline, no API key needed.

# test_load_system_prompt_returns_text
#   The prompt is non-empty and mentions "postgres".

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from analyst.llm.baseline import (
  CONDITIONS,
  build_cached_parts,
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
    self.prefixes = []

  def complete(self, system, user, prefix=""):
    self.calls.append((system, user))
    self.prefixes.append(prefix)
    return Completion("```sql\nSELECT 1;\n```", 10, 3, 0.5, "fake-model", None, 6, 2)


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


def test_conditions_c3_and_c4_use_retrieved_layer_with_the_c_prompt():
  c3, c4 = CONDITIONS["baseline_c3"], CONDITIONS["baseline_c4"]
  assert (c3.use_evidence, c3.use_layer, c3.layer_mode) == (False, True, "retrieved")
  assert (c4.use_evidence, c4.use_layer, c4.layer_mode) == (True, True, "retrieved")
  assert c3.prompt_version == c4.prompt_version == CONDITIONS["baseline_c"].prompt_version
  assert c3.run_name == "baseline_c3_v1"


def test_predictor_c3_retrieves_per_question_and_never_uses_the_full_layer():
  qs = [
    SimpleNamespace(db_id="toy", question="How many loans?", evidence="hint one"),
    SimpleNamespace(db_id="toy", question="Which accounts?", evidence="hint two"),
  ]
  client = FakeClient()
  with (
    patch("analyst.llm.baseline.schema_text", return_value="S"),
    patch("analyst.llm.baseline.render_layer", side_effect=AssertionError("full layer used")),
    patch("analyst.llm.baseline.load_tables", return_value=["T"]) as load,
    patch("analyst.llm.baseline.render_for_question", return_value="TABLE x: y") as render,
  ):
    predictor = make_single_call_predictor(client, None, CONDITIONS["baseline_c3"])
    for q in qs:
      predictor(q)
  assert load.call_count == 1  # tables are parsed once per database
  # C3 has no hint, so the retriever sees the question only
  assert [c.args[1] for c in render.call_args_list] == ["How many loans?", "Which accounts?"]
  assert "<semantic_layer>TABLE x: y</semantic_layer>" in client.calls[0][1]
  assert "hint one" not in client.calls[0][1]


def test_predictor_c4_retriever_also_sees_the_hint():
  q = SimpleNamespace(db_id="toy", question="How many loans?", evidence="status = 'A'")
  with (
    patch("analyst.llm.baseline.schema_text", return_value="S"),
    patch("analyst.llm.baseline.load_tables", return_value=["T"]),
    patch("analyst.llm.baseline.render_for_question", return_value="TABLE x: y") as render,
  ):
    make_single_call_predictor(FakeClient(), None, CONDITIONS["baseline_c4"])(q)
  assert render.call_args.args[1] == "How many loans? status = 'A'"


def test_build_cached_parts_puts_the_question_last_and_the_schema_first():
  prefix, tail = build_cached_parts("Q?", "S", "hint", "TABLE t: x", layer_in_prefix=False)
  assert prefix == "<schema>S</schema>"
  assert tail == (
    "<semantic_layer>TABLE t: x</semantic_layer>\n\n<evidence>hint</evidence>\n\n"
    "<question>Q?</question>"
  )


def test_build_cached_parts_full_layer_goes_in_the_cacheable_prefix():
  prefix, tail = build_cached_parts("Q?", "S", "", "TABLE t: x", layer_in_prefix=True)
  assert prefix == "<schema>S</schema>\n\n<semantic_layer>TABLE t: x</semantic_layer>"
  assert tail == "<question>Q?</question>"


def test_build_cached_parts_blank_layer_and_evidence_are_left_out():
  assert build_cached_parts("Q?", "S", " ", " ", True) == (
    "<schema>S</schema>",
    "<question>Q?</question>",
  )


def test_predictor_cached_sends_prefix_marks_version_and_reports_cache_tokens():
  q = SimpleNamespace(db_id="toy", question="How many?", evidence="count = rows")
  client = FakeClient()
  with (
    patch("analyst.llm.baseline.schema_text", return_value="S"),
    patch("analyst.llm.baseline.render_layer", return_value="TABLE t: demo"),
  ):
    p = make_single_call_predictor(client, None, CONDITIONS["baseline_c2"], cached=True)(q)
  assert (
    client.prefixes[0] == "<schema>S</schema>\n\n<semantic_layer>TABLE t: demo</semantic_layer>"
  )
  assert client.calls[0][1] == "<evidence>count = rows</evidence>\n\n<question>How many?</question>"
  assert p.prompt_version == "baseline_c_v1+cache"
  assert (p.cache_read_tokens, p.cache_write_tokens) == (6, 2)


def test_predictor_cached_retrieved_layer_is_in_the_tail_not_the_prefix():
  q = SimpleNamespace(db_id="toy", question="How many?", evidence="hint")
  client = FakeClient()
  with (
    patch("analyst.llm.baseline.schema_text", return_value="S"),
    patch("analyst.llm.baseline.load_tables", return_value=["T"]),
    patch("analyst.llm.baseline.render_for_question", return_value="TABLE x: y"),
  ):
    make_single_call_predictor(client, None, CONDITIONS["baseline_c3"], cached=True)(q)
  assert client.prefixes[0] == "<schema>S</schema>"
  assert client.calls[0][1].startswith("<semantic_layer>TABLE x: y</semantic_layer>")
  assert client.calls[0][1].endswith("<question>How many?</question>")
  assert "hint" not in client.calls[0][1]  # C3 has no evidence


def test_predictor_uncached_default_is_unchanged_and_sends_no_prefix():
  client, prediction = _predict("baseline_b")
  assert client.prefixes == [""]
  assert prediction.prompt_version == "baseline_a_v2"
