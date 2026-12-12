"""Types shared by every predictor and the eval harness."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Prediction:
    sql: str
    model_latency_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    prompt_version: str = ""  # "" when no prompt was used (gold-as-prediction)
    model: str = ""  # model id the API reported, "" when no model was called
