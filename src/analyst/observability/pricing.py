"""Model prices, for the cost of each question in the app and on the admin dashboard.

Source: https://platform.claude.com/docs/en/about-claude/pricing, read 2026-12-22. Dollars per
million tokens. Cache writes use the 5-minute price. Haiku 5.5 costs more for prompts over 100,000
tokens; the agent's prompts stay far below that, so only the lower prices are listed.

An unknown model returns None: a cost is never guessed.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
  input_per_m: float
  output_per_m: float
  cache_write_per_m: float
  cache_read_per_m: float


PRICES: dict[str, Price] = {
  "claude-haiku-5-5": Price(0.10, 0.50, 0.125, 0.01),
  "claude-sonnet-5-5": Price(2.0, 10.0, 2.50, 0.10),
  "claude-sonnet-5-6": Price(2.0, 10.0, 2.50, 0.10),
  "claude-opus-5-5": Price(4.0, 20.0, 5.0, 0.20),
  "claude-opus-5-6": Price(4.0, 20.0, 5.0, 0.20),
}
PRICES_AS_OF = "2026-12-22"


def price_for(model: str) -> Price | None:
  """The price of a model id, also when the API reports it with a date suffix."""
  if model in PRICES:
    return PRICES[model]
  for name, price in PRICES.items():
    if model.startswith(name):
      return price
  return None


def cost_usd(
  model: str,
  input_tokens: int,
  output_tokens: int,
  cache_read_tokens: int = 0,
  cache_write_tokens: int = 0,
) -> float | None:
  """Dollar cost of one or more calls. input_tokens is the total, cache tokens are parts of it."""
  price = price_for(model)
  if price is None:
    return None
  uncached = max(0, input_tokens - cache_read_tokens - cache_write_tokens)
  return (
    uncached * price.input_per_m
    + output_tokens * price.output_per_m
    + cache_write_tokens * price.cache_write_per_m
    + cache_read_tokens * price.cache_read_per_m
  ) / 1_000_000
