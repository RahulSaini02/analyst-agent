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
