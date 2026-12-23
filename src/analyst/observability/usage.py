"""Usage log of the app: one row per question asked, for the admin dashboard.

SQLite (standard library) in a git-ignored file, so the app needs no second database server. The
BIRD database stays read-only: this log never goes there.

Each row is one agent run: the question, the database, how it ended (answered, low_confidence,
clarify, abstained, failed, error), the confidence, the SQL, the answer text, tokens, cost,
latency, and the user's thumbs up or down. A run that follows a clarifying question points to the
run that asked it (parent_id), so the dashboard can count how often asking helped.

Timestamps are UTC ISO strings, so they sort as text and group by day with substr().
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).parents[3] / "data/app/usage.sqlite"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS queries (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  session_id TEXT,
  user_name TEXT,
  db_id TEXT NOT NULL,
  question TEXT NOT NULL,
  status TEXT NOT NULL,
  confidence REAL,
  sql TEXT,
  row_count INTEGER,
  answer TEXT,
  clarifying_question TEXT,
  clarification TEXT,
  parent_id TEXT,
  model TEXT,
  prompt_version TEXT,
  input_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0,
  cache_read_tokens INTEGER DEFAULT 0,
  cache_write_tokens INTEGER DEFAULT 0,
  cost_usd REAL,
  latency_s REAL,
  candidates INTEGER,
  agreement REAL,
  narrator_fallback INTEGER DEFAULT 0,
  error TEXT,
  feedback INTEGER,
  feedback_note TEXT,
  feedback_at TEXT
);
CREATE INDEX IF NOT EXISTS queries_created ON queries (created_at);
CREATE INDEX IF NOT EXISTS queries_db ON queries (db_id);
"""

STATUSES = ("answered", "low_confidence", "clarify", "abstained", "failed", "error")


def now_iso() -> str:
  return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class QueryLog:
  db_id: str
  question: str
  status: str
  id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
  created_at: str = field(default_factory=now_iso)
  session_id: str | None = None
  user_name: str | None = None
  confidence: float | None = None
  sql: str | None = None
  row_count: int | None = None
  answer: str | None = None
  clarifying_question: str | None = None
  clarification: str | None = None
  parent_id: str | None = None
  model: str | None = None
  prompt_version: str | None = None
  input_tokens: int = 0
  output_tokens: int = 0
  cache_read_tokens: int = 0
  cache_write_tokens: int = 0
  cost_usd: float | None = None
  latency_s: float | None = None
  candidates: int | None = None
  agreement: float | None = None
  narrator_fallback: bool = False
  error: str | None = None
  feedback: int | None = None
  feedback_note: str | None = None
  feedback_at: str | None = None


class UsageStore:
  def __init__(self, path: Path | str = DEFAULT_PATH):
    self.path = Path(path)
    if str(path) != ":memory:":
      self.path.parent.mkdir(parents=True, exist_ok=True)
    self._lock = threading.Lock()
    self._conn = sqlite3.connect(str(path), check_same_thread=False)
    self._conn.row_factory = sqlite3.Row
    with self._lock:
      self._conn.executescript(_SCHEMA)
      self._conn.commit()

  def _query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    with self._lock:
      return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

  def record(self, entry: QueryLog) -> QueryLog:
    if entry.status not in STATUSES:
      raise ValueError(f"unknown status {entry.status!r}")
    data = asdict(entry)
    data["narrator_fallback"] = int(bool(data["narrator_fallback"]))
    columns = ", ".join(data)
    marks = ", ".join("?" for _ in data)
    with self._lock:
      self._conn.execute(
        f"INSERT OR REPLACE INTO queries ({columns}) VALUES ({marks})", tuple(data.values())
      )
      self._conn.commit()
    return entry

  def get(self, query_id: str) -> dict[str, Any] | None:
    rows = self._query("SELECT * FROM queries WHERE id = ?", (query_id,))
    return rows[0] if rows else None

  def set_feedback(self, query_id: str, value: int, note: str = "") -> bool:
    """value is 1 (helpful) or -1 (wrong). Returns False when the query id is unknown."""
    if value not in (1, -1):
      raise ValueError("feedback must be 1 or -1")
    with self._lock:
      cur = self._conn.execute(
        "UPDATE queries SET feedback = ?, feedback_note = ?, feedback_at = ? WHERE id = ?",
        (value, note.strip() or None, now_iso(), query_id),
      )
      self._conn.commit()
      return cur.rowcount == 1

  def recent(
    self,
    limit: int = 100,
    db_id: str | None = None,
    status: str | None = None,
    session_id: str | None = None,
  ) -> list[dict[str, Any]]:
    where, params = [], []
    for column, value in (("db_id", db_id), ("status", status), ("session_id", session_id)):
      if value:
        where.append(f"{column} = ?")
        params.append(value)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    return self._query(
      f"SELECT * FROM queries {clause} ORDER BY created_at DESC LIMIT ?", (*params, int(limit))
    )

  def stats(self, days: int | None = None) -> dict[str, Any]:
    """Totals for the dashboard tiles. days=None covers everything."""
    clause, params = "", ()
    if days is not None:
      since = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
      clause, params = "WHERE created_at >= ?", (since,)
    row = self._query(
      f"""
      SELECT COUNT(*) AS runs,
        SUM(parent_id IS NULL) AS questions,
        SUM(status = 'answered') AS answered,
        SUM(status = 'low_confidence') AS low_confidence,
        SUM(status = 'clarify') AS clarify,
        SUM(status = 'abstained') AS abstained,
        SUM(status IN ('failed', 'error')) AS failed,
        SUM(feedback = 1) AS thumbs_up,
        SUM(feedback = -1) AS thumbs_down,
        SUM(COALESCE(cost_usd, 0)) AS cost_usd,
        AVG(latency_s) AS avg_latency_s,
        AVG(confidence) AS avg_confidence,
        SUM(input_tokens) AS input_tokens,
        SUM(output_tokens) AS output_tokens,
        SUM(narrator_fallback) AS narrator_fallbacks,
        COUNT(DISTINCT session_id) AS sessions
      FROM queries {clause}
      """,
      params,
    )[0]
    stats = {k: (v or 0) for k, v in row.items()}
    latencies = [
      r["latency_s"]
      for r in self._query(
        f"SELECT latency_s FROM queries {clause} {'AND' if clause else 'WHERE'} "
        "latency_s IS NOT NULL ORDER BY latency_s",
        params,
      )
    ]
    stats["median_latency_s"] = latencies[len(latencies) // 2] if latencies else 0.0
    stats["p90_latency_s"] = latencies[int(len(latencies) * 0.9)] if latencies else 0.0
    rated = stats["thumbs_up"] + stats["thumbs_down"]
    stats["helpful_rate"] = stats["thumbs_up"] / rated if rated else None
    stats["cost_per_question"] = stats["cost_usd"] / stats["questions"] if stats["questions"] else 0
    return stats

  def daily(self, days: int = 30) -> list[dict[str, Any]]:
    """Runs, cost and outcomes per UTC day."""
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
    return self._query(
      """
      SELECT substr(created_at, 1, 10) AS day, status, COUNT(*) AS runs,
        SUM(COALESCE(cost_usd, 0)) AS cost_usd, AVG(latency_s) AS avg_latency_s
      FROM queries WHERE created_at >= ? GROUP BY day, status ORDER BY day
      """,
      (since,),
    )

  def by_database(self) -> list[dict[str, Any]]:
    return self._query(
      """
      SELECT db_id, COUNT(*) AS runs, SUM(status = 'answered') AS answered,
        SUM(status = 'clarify') AS clarify, SUM(feedback = 1) AS thumbs_up,
        SUM(feedback = -1) AS thumbs_down, AVG(confidence) AS avg_confidence,
        SUM(COALESCE(cost_usd, 0)) AS cost_usd
      FROM queries GROUP BY db_id ORDER BY runs DESC
      """
    )

  def clarification_outcomes(self) -> dict[str, int]:
    """After a clarifying question: how many users answered, and how the follow-up run ended."""
    asked = self._query("SELECT COUNT(*) AS n FROM queries WHERE status = 'clarify'")[0]["n"]
    rows = self._query(
      """
      SELECT child.status AS status, COUNT(*) AS n FROM queries child
      JOIN queries parent ON child.parent_id = parent.id
      WHERE parent.status = 'clarify' GROUP BY child.status
      """
    )
    follow = {r["status"]: r["n"] for r in rows}
    return {"asked": asked, "answered_by_user": sum(follow.values()), **follow}
