# Tests for src/analyst/llm/client.py. All offline: inject a stub, never call the API.

from types import SimpleNamespace

import httpx2 as httpx  # the anthropic SDK uses httpx2; plain httpx objects are rejected
import pytest
from anthropic import Anthropic

from analyst.llm.client import AnthropicClient


class FakeMessages:
    """Stands in for client.messages. Records the kwargs of every create() call."""

    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class FakeAnthropic:
    def __init__(self, response):
        self.messages = FakeMessages(response)


def make_response(blocks=None, model="claude-fake", stop_reason="end_turn"):
    if blocks is None:
        blocks = [SimpleNamespace(type="text", text="SELECT 1;")]
    return SimpleNamespace(
        content=blocks,
        usage=SimpleNamespace(input_tokens=11, output_tokens=7),
        model=model,
        stop_reason=stop_reason,
    )


def make_client(response=None, **kwargs):
    fake = FakeAnthropic(response or make_response())
    return AnthropicClient("claude-fake", 100, client=fake, **kwargs), fake


# test_complete_returns_completion_fields
#   Text, token counts, model and stop_reason are copied from the fake response.
def test_complete_returns_completion_fields():
    client, _ = make_client(make_response(model="claude-x", stop_reason="max_tokens"))

    result = client.complete("sys", "user")

    assert result.text == "SELECT 1;"
    assert result.input_tokens == 11
    assert result.output_tokens == 7
    assert result.model == "claude-x"
    assert result.stop_reason == "max_tokens"


# test_complete_joins_only_text_blocks
#   A response with a thinking block plus a text block returns only the text.
def test_complete_joins_only_text_blocks():
    blocks = [
        SimpleNamespace(type="thinking", thinking="let me think"),  # has no .text
        SimpleNamespace(type="text", text="SELECT "),
        SimpleNamespace(type="text", text="1;"),
    ]
    client, _ = make_client(make_response(blocks))

    assert client.complete("sys", "user").text == "SELECT 1;"


# test_complete_latency_is_measured
#   latency_s is a float >= 0 (not a fixed placeholder).
def test_complete_latency_is_measured():
    client, _ = make_client()

    latency = client.complete("sys", "user").latency_s

    assert isinstance(latency, float)
    assert latency >= 0


# test_complete_passes_system_and_user_separately
#   The fake records its kwargs: `system` holds the system prompt, and messages has
#   exactly one user turn. This guards the old "system sent as assistant" bug.
def test_complete_passes_system_and_user_separately():
    client, fake = make_client()

    client.complete("the system prompt", "the question")

    call = fake.messages.calls[0]
    assert call["system"] == "the system prompt"
    assert call["messages"] == [{"role": "user", "content": "the question"}]


# test_default_thinking_is_between_tools
#   With no thinking argument, the call sends {"type": "between_tools"} (what the API asks for).
def test_default_thinking_is_between_tools():
    client, fake = make_client()

    client.complete("sys", "user")

    assert fake.messages.calls[0]["thinking"] == {"type": "between_tools"}


# test_retry_after_rate_limit  (the T4.2 "done when" check)
#   Retries live in the SDK (max_retries=3 set in AnthropicClient). A fake httpx
#   transport returns 429 twice and then 200; the call must succeed on the 3rd try.
def test_retry_after_rate_limit(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr("time.sleep", lambda _seconds: None)  # no real backoff sleeping

    attempts = []

    def handler(request):
        attempts.append(request)
        if len(attempts) <= 2:
            return httpx.Response(
                429,
                json={
                    "type": "error",
                    "error": {"type": "rate_limit_error", "message": "slow down"},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-fake",
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "content": [{"type": "text", "text": "SELECT 1;"}],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )

    client = AnthropicClient("claude-fake", 100)
    # Swap only the transport; keep the retry setting AnthropicClient chose for itself.
    client.client = Anthropic(
        api_key="test-key",
        max_retries=client.client.max_retries,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    result = client.complete("sys", "user")

    assert result.text == "SELECT 1;"
    assert len(attempts) == 3


def test_retry_gives_up_after_max_retries(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    handler = lambda request: httpx.Response(  # noqa: E731
        429, json={"type": "error", "error": {"type": "rate_limit_error", "message": "no"}}
    )
    client = AnthropicClient("claude-fake", 100)
    client.client = Anthropic(
        api_key="test-key",
        max_retries=client.client.max_retries,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(Exception, match="429|rate"):
        client.complete("sys", "user")


# test_prefix_is_sent_first_and_marked_for_caching
#   The prefix becomes the first content block with cache_control; the user text follows it.
def test_prefix_is_sent_first_and_marked_for_caching():
    client, fake = make_client()

    client.complete("sys", "the question", prefix="the schema")

    content = fake.messages.calls[0]["messages"][0]["content"]
    assert content == [
        {"type": "text", "text": "the schema", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "the question"},
    ]


# test_without_prefix_the_user_text_is_sent_unchanged
def test_without_prefix_the_user_text_is_sent_unchanged():
    client, fake = make_client()

    client.complete("sys", "the question")

    assert fake.messages.calls[0]["messages"][0]["content"] == "the question"


# test_cache_tokens_are_added_to_the_input_total_and_reported
#   The API's input_tokens excludes cached tokens, so the total must add them back.
def test_cache_tokens_are_added_to_the_input_total_and_reported():
    response = make_response()
    response.usage = SimpleNamespace(
        input_tokens=50,
        output_tokens=7,
        cache_read_input_tokens=900,
        cache_creation_input_tokens=100,
    )
    client, _ = make_client(response)

    result = client.complete("sys", "user", prefix="p")

    assert result.input_tokens == 1050
    assert (result.cache_read_tokens, result.cache_write_tokens) == (900, 100)


# test_missing_or_none_cache_fields_count_as_zero
def test_missing_or_none_cache_fields_count_as_zero():
    response = make_response()
    response.usage = SimpleNamespace(
        input_tokens=11, output_tokens=7, cache_read_input_tokens=None
    )
    client, _ = make_client(response)

    result = client.complete("sys", "user")

    assert (result.input_tokens, result.cache_read_tokens, result.cache_write_tokens) == (11, 0, 0)


# test_effort_is_sent_as_output_config_only_when_set
def test_effort_is_sent_as_output_config_only_when_set():
    client, fake = make_client(effort="medium")
    client.complete("sys", "user")
    assert fake.messages.calls[0]["output_config"] == {"effort": "medium"}

    client, fake = make_client()
    client.complete("sys", "user")
    assert "output_config" not in fake.messages.calls[0]


class Block:
    """A response block with the bits converse() reads: attributes and model_dump."""

    def __init__(self, **fields):
        self.__dict__.update(fields)
        self._fields = fields

    def model_dump(self, exclude_none=False):
        return {k: v for k, v in self._fields.items() if not (exclude_none and v is None)}


# test_converse_returns_tool_uses_and_the_raw_blocks_unchanged
#   Thinking blocks must be sent back as they came, so assistant_content keeps every block.
def test_converse_returns_tool_uses_and_the_raw_blocks_unchanged():
    blocks = [
        Block(type="thinking", thinking="", signature="sig", extra=None),
        Block(type="text", text="Let me look."),
        Block(type="tool_use", id="tu1", name="get_schema", input={"tables": ["loan"]}),
    ]
    response = make_response(blocks, stop_reason="tool_use")
    response.usage = SimpleNamespace(
        input_tokens=5, output_tokens=9, cache_read_input_tokens=80, cache_creation_input_tokens=15
    )
    client, fake = make_client(response, effort="medium")

    turn = client.converse(
        "sys",
        [{"role": "user", "content": "q"}],
        [{"name": "get_schema"}],
        tool_choice={"type": "auto"},
    )

    assert turn.text == "Let me look."
    assert [(u.id, u.name, u.input) for u in turn.tool_uses] == [
        ("tu1", "get_schema", {"tables": ["loan"]})
    ]
    assert turn.assistant_content[0] == {"type": "thinking", "thinking": "", "signature": "sig"}
    assert len(turn.assistant_content) == 3
    assert (turn.input_tokens, turn.output_tokens) == (100, 9)
    assert (turn.cache_read_tokens, turn.cache_write_tokens) == (80, 15)
    assert turn.stop_reason == "tool_use"
    sent = fake.messages.calls[0]
    assert sent["tools"] == [{"name": "get_schema"}] and sent["tool_choice"] == {"type": "auto"}
    assert sent["output_config"] == {"effort": "medium"} and sent["system"] == "sys"


# test_converse_omits_tool_choice_and_effort_when_not_given
def test_converse_omits_tool_choice_and_effort_when_not_given():
    client, fake = make_client(make_response([Block(type="text", text="done")]))
    turn = client.converse("sys", [], [])
    assert turn.tool_uses == [] and turn.text == "done"
    assert "tool_choice" not in fake.messages.calls[0]
    assert "output_config" not in fake.messages.calls[0]
