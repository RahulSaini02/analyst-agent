"""Format of one semantic layer file, one per table (T8.1, T8.4).

Every description, value map, join and metric carries a confidence level.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

Confidence = Literal["high", "medium", "low"]
Source = Literal["llm_draft", "schema", "human_approved", "human_rejected"]


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelled key in a review edit fails


class Column(Entry):
    description: str
    values: dict[str, str] = {}  # stored value -> meaning
    notes: str = ""  # caveats for SQL writers, e.g. "'-' means missing"
    confidence: Confidence
    source: Source = "llm_draft"


class Join(Entry):
    column: str
    references: str  # "table.column"
    confidence: Confidence
    source: Source = "schema"


class Metric(Entry):
    name: str
    description: str
    sql: str
    confidence: Confidence
    source: Source = "llm_draft"


class Table(Entry):
    database: str
    table: str
    description: str
    confidence: Confidence
    source: Source = "llm_draft"
    columns: dict[str, Column]
    joins: list[Join] = []
    metrics: list[Metric] = []
