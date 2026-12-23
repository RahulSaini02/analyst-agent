from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from anthropic import Anthropic
from dotenv import dotenv_values, load_dotenv

# Repo root is three levels above src/analyst/llm/client.py.
ENV_PATH = Path(__file__).resolve().parents[3] / ".env"


def load_api_key() -> str | None:
    """Load .env and return the API key.

    override=True makes the .env value beat a stale ANTHROPIC_API_KEY already set in the
    shell. The SDK also reads ANTHROPIC_AUTH_TOKEN and sends it as a bearer token, which
    can take precedence over the API key and cause "401 Invalid bearer token", so it is
    dropped from this process when .env supplies a key. The key is never printed or logged.
    """
    load_dotenv(ENV_PATH, override=True)
    if dotenv_values(ENV_PATH).get("ANTHROPIC_API_KEY"):
        os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
    return os.getenv("ANTHROPIC_API_KEY")


class ModelClient(Protocol):
    def complete(self, system: str, user: str, prefix: str = "") -> Completion: ...


@dataclass
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    latency_s: float
    model: str
    stop_reason: str | None = None
    # Subsets of input_tokens. input_tokens is the total: uncached plus these two.
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    # The model's thinking as the API returned it (summarized), for traces; never parsed.
    thinking: str = ""


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict


@dataclass
class ModelTurn:
    """One model reply in a tool-use conversation.

    assistant_content is the reply exactly as returned (thinking, text and tool_use blocks as
    plain dicts). Send it back unchanged as the next assistant message: thinking blocks must be
    passed back unmodified together with the tool results.
    """

    text: str
    tool_uses: list[ToolUse]
    assistant_content: list[dict]
    stop_reason: str | None
    input_tokens: int
    output_tokens: int
    latency_s: float
    model: str
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


class AnthropicClient:
    def __init__(self, model, max_tokens, thinking=None, client=None, effort=None):
        if thinking is None:
            thinking = {"type": "between_tools"}

        self.model = model
        self.max_tokens = max_tokens
        self.thinking = thinking
        self.effort = effort  # "low" | "medium" | "high", sent as output_config.effort
        # An injected client lets tests pass a fake and never touch the network.
        self.client = client or Anthropic(api_key=load_api_key(), max_retries=3, timeout=60)

    def complete(self, system, user, prefix="") -> Completion:
        """One call. A non-empty prefix is sent first and marked for prompt caching.

        The cache covers everything up to and including the prefix (system prompt, then the
        prefix), so put what repeats across questions there and the question in `user`.
        """
        if prefix:
            content = [
                {"type": "text", "text": prefix, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": user},
            ]
        else:
            content = user
        extra = {"output_config": {"effort": self.effort}} if self.effort else {}

        start = time.perf_counter()
        response = self.client.messages.create(
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
            model=self.model,
            thinking=self.thinking,
            **extra,
        )

        text, thinking = "", ""

        for block in response.content:
            if block.type == "text":
                text += block.text
            elif block.type == "thinking":
                thinking += getattr(block, "thinking", "") or ""
            elif block.type == "redacted_thinking":
                thinking += "[redacted thinking]"

        usage = response.usage
        cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
        return Completion(
            text=text,
            # The API reports uncached input only; add the cached parts so this is the total.
            input_tokens=usage.input_tokens + cache_read + cache_write,
            output_tokens=usage.output_tokens,
            latency_s=time.perf_counter() - start,
            model=response.model,
            stop_reason=response.stop_reason,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            thinking=thinking,
        )

    def converse(self, system, messages, tools, tool_choice=None) -> ModelTurn:
        """One turn of a tool-use conversation. The caller keeps the message list."""
        extra = {"output_config": {"effort": self.effort}} if self.effort else {}
        if tool_choice:
            extra["tool_choice"] = tool_choice

        start = time.perf_counter()
        response = self.client.messages.create(
            max_tokens=self.max_tokens,
            system=system,
            messages=messages,
            tools=tools,
            model=self.model,
            thinking=self.thinking,
            **extra,
        )

        text, tool_uses, content = "", [], []
        for block in response.content:
            content.append(block.model_dump(exclude_none=True))
            if block.type == "text":
                text += block.text
            elif block.type == "tool_use":
                tool_uses.append(ToolUse(block.id, block.name, dict(block.input)))

        usage = response.usage
        cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
        return ModelTurn(
            text=text,
            tool_uses=tool_uses,
            assistant_content=content,
            stop_reason=response.stop_reason,
            input_tokens=usage.input_tokens + cache_read + cache_write,
            output_tokens=usage.output_tokens,
            latency_s=time.perf_counter() - start,
            model=response.model,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
        )
