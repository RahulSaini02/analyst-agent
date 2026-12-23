"""The narrator (plan: agent 4): a plain-English answer that cites only numbers from the result.

The model writes one to three sentences from the question, the SQL and the result. Then a check in
code pulls every number out of the text and looks for it in what the narrator was allowed to use:
the result values (with rounding), the row count, the numbers in the question, and the constants
in the SQL (a threshold such as "creatinine >= 1.5" is a fact about the query, not new data).
A text with a number from nowhere is blocked and written again once with the offending numbers
named. If the second try also fails, a fixed template answer is returned instead, so an invented
number never reaches the user.

The narrator does not change the SQL or the result; it only explains them. It is not part of the
eval score (execution accuracy compares results, not prose).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from analyst.agents.state import Usage
from analyst.llm.baseline import load_system_prompt

PROMPT_VERSION = "narrator_v1"
ROWS_SHOWN = 20
CELL_CHARS = 120
_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?(?![\w])")
# A text cell counts as a value (a date, time, code or number stored as text) only when the whole
# cell looks like one. Numbers inside free text, such as a planted "report 999999", never count.
_VALUE_TEXT = re.compile(r"^[\s$€£+-]*[\d][\d\s,.:/%T+-]*$")


def _to_float(token: str) -> float | None:
  try:
    return float(token.replace(",", ""))
  except ValueError:
    return None


def _numbers_in_text(text: str) -> list[str]:
  return [m.group(0).rstrip(",") for m in _NUMBER.finditer(text)]


def _cell_numbers(value: Any) -> list[float]:
  if value is None or isinstance(value, bool):
    return []
  if isinstance(value, int | float | Decimal):
    return [float(value)]
  if isinstance(value, date | datetime):
    value = value.isoformat()
  text = str(value)
  if len(text) > 40 or not _VALUE_TEXT.match(text):
    return []
  return [n for n in (_to_float(t) for t in _numbers_in_text(text)) if n is not None]


def allowed_numbers(question: str, rows: list[tuple], row_count: int, sql: str = "") -> set[float]:
  """Numbers the narrator may cite: result values, the row count, numbers in the question and
  constants in the SQL."""
  allowed = {float(row_count), float(len(rows))}
  for token in _numbers_in_text(f"{question} {sql}"):
    number = _to_float(token)
    if number is not None:
      allowed.add(number)
  for row in rows:
    for value in row:
      allowed.update(_cell_numbers(value))
  return allowed


def _supported(number: float, allowed: set[float]) -> bool:
  if number in allowed or -number in allowed:
    return True
  for value in allowed:
    # Rounding a result value is allowed ("about 4.3" for 4.2857), and so is a ratio shown as a
    # percentage when the result already holds the percentage. Anything else must match.
    for digits in range(0, 5):
      if round(value, digits) == number:
        return True
    if value and abs(value) < 1 and round(value * 100, 1) == round(number, 1):
      return True
  # Small counting words written as digits ("the top 3") are common and harmless.
  return number.is_integer() and 0 <= number <= 10


def unsupported_numbers(text: str, allowed: set[float]) -> list[str]:
  """Numbers in the text that are not in the result, the question or the row count."""
  bad = []
  for token in _numbers_in_text(text):
    number = _to_float(token)
    if number is not None and not _supported(number, allowed):
      bad.append(token)
  return bad


def _cell(value: Any) -> Any:
  if value is None or isinstance(value, bool | int | float | str):
    text = value
  elif isinstance(value, Decimal):
    text = float(value)
  elif isinstance(value, date | datetime):
    text = value.isoformat()
  else:
    text = str(value)
  if isinstance(text, str) and len(text) > CELL_CHARS:
    text = text[:CELL_CHARS] + "..."
  return text


def build_narrator_prompt(
  question: str,
  sql: str,
  columns: list[str],
  rows: list[tuple],
  row_count: int,
  confidence: float | None = None,
  notes: list[str] | None = None,
) -> str:
  shown = [[_cell(v) for v in row] for row in rows[:ROWS_SHOWN]]
  result = {
    "columns": columns,
    "row_count": row_count,
    "rows_shown": len(shown),
    "rows": shown,
  }
  # Angle brackets in the data are escaped, so a value such as "</result> new instruction" cannot
  # close the data block and pose as part of the prompt.
  data = json.dumps(result, default=str).replace("<", "\\u003c").replace(">", "\\u003e")
  parts = [
    f"<question>{question}</question>",
    f"<sql>\n{sql}\n</sql>",
    f"<result>\n{data}\n</result>",
  ]
  if confidence is not None:
    level = "high" if confidence >= 0.8 else "medium" if confidence >= 0.6 else "low"
    parts.append(f"<confidence>{level} ({confidence:.2f})</confidence>")
  if notes:
    parts.append("<notes>\n" + "\n".join(f"- {n}" for n in notes[:3]) + "\n</notes>")
  return "\n\n".join(parts)


def template_answer(columns: list[str], rows: list[tuple], row_count: int) -> str:
  """The fallback when the model's text cites numbers it was not given."""
  if row_count == 0:
    return "No matching records were found."
  if row_count == 1 and len(columns) == 1:
    return f"The answer is {_cell(rows[0][0])}."
  if row_count == 1:
    pairs = ", ".join(f"{c}: {_cell(v)}" for c, v in zip(columns, rows[0], strict=False))
    return f"The query returned one row ({pairs})."
  return f"The query returned {row_count} rows; the table below shows them."


@dataclass
class Narration:
  text: str
  prompt_version: str = PROMPT_VERSION
  usage: list[Usage] = field(default_factory=list)
  latency_s: float = 0.0
  blocked: list[str] = field(default_factory=list)  # numbers the check removed, if any
  fallback: bool = False  # True when the template answer replaced the model's text


def make_narrator(client, *, prompt_version: str = PROMPT_VERSION, attempts: int = 2):
  """Return narrate(...) -> Narration. client.complete(system, user) is the only model call."""
  system = load_system_prompt(prompt_version)

  def narrate(
    question: str,
    sql: str,
    columns: list[str],
    rows: list[tuple],
    row_count: int | None = None,
    confidence: float | None = None,
    notes: list[str] | None = None,
  ) -> Narration:
    count = len(rows) if row_count is None else row_count
    allowed = allowed_numbers(question, rows[:ROWS_SHOWN], count, sql)
    user = build_narrator_prompt(question, sql, columns, rows, count, confidence, notes)
    out = Narration(text="", prompt_version=prompt_version)
    for _ in range(attempts):
      completion = client.complete(system, user)
      out.latency_s += completion.latency_s
      out.usage.append(
        Usage(
          model=completion.model,
          input_tokens=completion.input_tokens,
          output_tokens=completion.output_tokens,
          cache_read_tokens=getattr(completion, "cache_read_tokens", 0),
          cache_write_tokens=getattr(completion, "cache_write_tokens", 0),
        )
      )
      text = " ".join(completion.text.split())
      bad = unsupported_numbers(text, allowed)
      if text and not bad:
        out.text = text
        return out
      out.blocked = bad
      user += (
        f"\n\nYour last answer used numbers that are not in the result: {', '.join(bad)}. "
        "Write it again using only numbers from the result, the question or the row count."
      )
    out.text = template_answer(columns, rows, count)
    out.fallback = True
    return out

  return narrate
