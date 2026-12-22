"""Pick the semantic layer tables a question needs (T10 follow-up).

Sending the whole layer cost 3.7 times more per question and did not raise accuracy, so the
prompt gets only the tables most related to the question. No model call: plain word overlap
between the question and each table's names, descriptions and value meanings.

The full CREATE TABLE schema is still sent for every table, so a table missed here only loses
its notes, not its existence.
"""

from __future__ import annotations

import math
import re

from analyst.semantic.model import Table

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
  """
  a an and are as at be by for from has have how in is it its of on or that the their there
  this to was were what when where which who whom with many much did does do list name give
  state tell show please all any each per than then them these those into out over under
  """.split()
)

# Weights: a word in a table or column name says more than one in a description.
W_TABLE_NAME = 3.0
W_COLUMN_NAME = 2.0
W_TEXT = 1.0


def words(text: str) -> set[str]:
  """Lower-case words of text, split on punctuation and underscores, with a crude plural stem."""
  out = set()
  for w in _WORD.findall(text.lower()):
    if w in _STOP or len(w) < 2:
      continue
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
      w = w[:-1]
    out.add(w)
  return out


def _table_text(table: Table) -> set[str]:
  """Words from the table description and from each column's description, notes and values."""
  found = words(table.description)
  for col in table.columns.values():
    if col.source == "human_rejected":
      continue
    found |= words(col.description) | words(col.notes)
    for key, meaning in col.values.items():
      found |= words(str(key)) | words(meaning)
  return found


def _table_names(table: Table) -> set[str]:
  return words(table.table)


def _column_names(table: Table) -> set[str]:
  found: set[str] = set()
  for name, col in table.columns.items():
    if col.source != "human_rejected":
      found |= words(name)
  return found


def score_tables(question: str, tables: list[Table]) -> dict[str, float]:
  """Score every table by idf-weighted word overlap with the question. Higher is closer."""
  q = words(question)
  if not tables or not q:
    return {t.table: 0.0 for t in tables}

  name_sets = {t.table: _table_names(t) for t in tables}
  column_sets = {t.table: _column_names(t) for t in tables}
  text_sets = {t.table: _table_text(t) for t in tables}
  n = len(tables)

  def idf(word: str) -> float:
    holders = sum(
      word in name_sets[k] or word in column_sets[k] or word in text_sets[k] for k in name_sets
    )
    return math.log(1 + n / holders) if holders else 0.0

  scores = {}
  for key in name_sets:
    total = 0.0
    for w in q:
      weight = idf(w)
      if w in name_sets[key]:
        total += W_TABLE_NAME * weight
      if w in column_sets[key]:
        total += W_COLUMN_NAME * weight
      if w in text_sets[key]:
        total += W_TEXT * weight
    scores[key] = total
  return scores


def fk_neighbours(names: list[str], tables: list[Table]) -> set[str]:
  """Tables joined to any of names by a foreign key, in either direction."""
  wanted = set(names)
  found: set[str] = set()
  for t in tables:
    for j in t.joins:
      if j.source == "human_rejected":
        continue
      target = j.references.split(".")[0]
      if t.table in wanted:
        found.add(target)
      if target in wanted:
        found.add(t.table)
  return found


def select_tables(
  question: str,
  tables: list[Table],
  k: int = 4,
  min_ratio: float = 0.35,
  expand: int = 1,
) -> list[str]:
  """Names of the tables to describe, best matches first, then foreign-key neighbours.

  Up to k tables are taken by score; tables far below the best score are dropped, and a score
  of zero is never returned. The foreign-key neighbours of the best `expand` tables are then
  added, because the other half of a join is the table most often needed next. Measured on the
  tuning questions this lifts recall of the tables the gold SQL uses from 87% to 96%.
  """
  scores = score_tables(question, tables)
  ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
  if not ranked or ranked[0][1] <= 0:
    return []
  best = ranked[0][1]
  chosen = [name for name, s in ranked[:k] if s > 0 and s >= min_ratio * best]
  known = {t.table for t in tables}
  extra = sorted((fk_neighbours(chosen[:expand], tables) & known) - set(chosen))
  return chosen + extra
