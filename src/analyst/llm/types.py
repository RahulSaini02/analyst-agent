"""Types shared by every predictor and the eval harness."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Prediction:
    sql: str
    model_latency_s: float = 0.0
    input_tokens: int = 0  # total input: uncached plus cache reads plus cache writes
    output_tokens: int = 0
    cache_read_tokens: int = 0  # part of input_tokens served from the prompt cache
    cache_write_tokens: int = 0  # part of input_tokens written to the prompt cache
    # Set by the agent: how the run ended, how sure it was, and how often the writer was retried.
    outcome: str = ""  # "answered" | "low_confidence" | "abstained" | "clarify" | "failed"
    confidence: float | None = None
    retries: int = 0
    clarified: bool = False  # the agent asked a question and the answer was used
    prompt_version: str = ""  # "" when no prompt was used (gold-as-prediction)
    model: str = ""  # model id the API reported, "" when no model was called
