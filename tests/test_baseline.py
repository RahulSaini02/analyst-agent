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
