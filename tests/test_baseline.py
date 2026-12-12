# Tests for src/analyst/llm/baseline.py. All offline, no API key needed.

# test_load_system_prompt_returns_text
#   The prompt is non-empty and mentions "postgres".

import pytest

from analyst.llm.baseline import build_user_message, extract_sql, load_system_prompt


def test_load_system_prompt_returns_text() -> str:
    prompt = load_system_prompt()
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
