"""Shared pieces of the app: cached services, colors, badges and small formatters.

Colors follow the data-viz reference palette (categorical slots in a fixed order, recessive grid
and axis inks). Status is never shown by color alone: every badge has an icon and a label.
"""

from __future__ import annotations

from collections import OrderedDict

import altair as alt
import streamlit as st

from analyst.observability.usage import UsageStore
from analyst.service.analyst import APP_DIR, AnalystService
from evals.runners.loader import load_questions
from evals.runners.split import load_split

# Reference palette, light mode.
SLOTS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
BLUE = SLOTS[0]
MUTED = "#c2c2c2"
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"

# Each outcome keeps its color everywhere (color follows the entity, never its rank).
OUTCOMES = OrderedDict(
  [
    ("answered", ("Answered", SLOTS[0])),
    ("low_confidence", ("Flagged low confidence", SLOTS[1])),
    ("clarify", ("Asked a question", SLOTS[2])),
    ("abstained", ("Abstained", SLOTS[3])),
    ("failed", ("Failed", SLOTS[7])),
    ("error", ("Error", SLOTS[6])),
  ]
)

BADGES = {
  "answered": ("✅", "High confidence"),
  "low_confidence": ("⚠️", "Low confidence: check before using"),
  "clarify": ("❓", "Needs one detail from you"),
  "abstained": ("⛔", "No reliable answer"),
  "failed": ("⛔", "Could not answer"),
  "error": ("⛔", "Something went wrong"),
}

PRETTY_DB = {
  "card_games": "Card games (Magic cards, sets, rulings)",
  "debit_card_specializing": "Debit card transactions (gas stations)",
  "european_football_2": "European football (matches, players, teams)",
  "financial": "Czech bank (accounts, loans, clients)",
  "formula_1": "Formula 1 (races, drivers, results)",
  "student_club": "Student club (events, budget, members)",
  "thrombosis_prediction": "Thrombosis study (patients, lab tests)",
  "toxicology": "Toxicology (molecules, atoms, bonds)",
}


def pretty_db(db_id: str) -> str:
  return PRETTY_DB.get(db_id, db_id.replace("_", " ").title())


@st.cache_resource(show_spinner="Starting the analyst: loading database schemas and models...")
def get_service() -> AnalystService:
  return AnalystService.from_env()


@st.cache_resource
def get_store() -> UsageStore:
  return UsageStore(APP_DIR / "usage.sqlite")


@st.cache_data
def example_questions(db_id: str, n: int = 3) -> list[str]:
  """A few simple benchmark questions from the tuning split, as starting points."""
  tuning = set(load_split().tuning)
  if db_id not in tuning:
    return []
  picks = [
    q.question
    for q in load_questions()
    if q.db_id == db_id and q.difficulty == "simple" and len(q.question) < 110
  ]
  return picks[:n]


def badge(status: str, confidence: float | None, agreement: float | None, k: int | None) -> None:
  icon, label = BADGES.get(status, ("•", status))
  bits = [f"{icon} **{label}**"]
  if agreement is not None and k:
    bits.append(f"{round(agreement * k)} of {k} candidate queries agreed")
  elif confidence is not None:
    bits.append(f"confidence {confidence:.0%}")
  st.caption(" · ".join(bits))


def fmt_cost(value: float | None) -> str:
  if value is None:
    return "n/a"
  return f"${value:.4f}" if value < 0.1 else f"${value:.2f}"


def fmt_pct(value: float | None, digits: int = 1) -> str:
  return "n/a" if value is None else f"{value * 100:.{digits}f}%"


def style(chart: alt.Chart, height: int = 260) -> alt.Chart:
  """Recessive grid and axes, text in text inks, no chart border."""
  return (
    chart.properties(height=height)
    .configure_axis(
      gridColor=GRID,
      domainColor=MUTED,
      tickColor=MUTED,
      labelColor=INK_2,
      titleColor=INK_2,
      labelFontSize=12,
      titleFontSize=12,
      titleFontWeight="normal",
    )
    .configure_legend(labelColor=INK_2, titleColor=INK_2, orient="top", title=None)
    .configure_view(strokeWidth=0)
  )


def unique_columns(columns: list[str]) -> list[str]:
  """Make column names unique for display (a query may return two columns with one name)."""
  seen: dict[str, int] = {}
  out = []
  for name in columns:
    name = name or "column"
    seen[name] = seen.get(name, 0) + 1
    out.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
  return out
