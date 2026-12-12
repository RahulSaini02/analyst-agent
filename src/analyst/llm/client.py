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
    def complete(self, system: str, user: str) -> Completion: ...


@dataclass
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    latency_s: float
    model: str
    stop_reason: str | None = None


class AnthropicClient:
    def __init__(self, model, max_tokens, thinking=None, client=None):
        if thinking is None:
            thinking = {"type": "between_tools"}

        self.model = model
        self.max_tokens = max_tokens
        self.thinking = thinking
        # An injected client lets tests pass a fake and never touch the network.
        self.client = client or Anthropic(api_key=load_api_key(), max_retries=3, timeout=60)

    def complete(self, system, user) -> Completion:
        start = time.perf_counter()
        response = self.client.messages.create(
            max_tokens=self.max_tokens,
            system=system,
            messages=[
                {
                    "role": "user",
                    "content": user,
                },
            ],
            model=self.model,
            thinking=self.thinking,
        )

        text = ""

        for block in response.content:
            if block.type == "text":
                text += block.text

        return Completion(
            text=text,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            latency_s=time.perf_counter() - start,
            model=response.model,
            stop_reason=response.stop_reason,
        )
