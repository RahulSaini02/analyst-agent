"""Append-only audit log of review decisions (T9.3).

One JSON object per line. Each record stores the hash of the record before it, so editing or
deleting an earlier line breaks the chain and verify() reports where.
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

GAP_SECONDS = 300  # a pause longer than this between decisions is not counted as review time


def canonical(data: dict) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(prev_hash: str, record: dict) -> str:
    return hashlib.sha256((prev_hash + canonical(record)).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]

    def append(self, record: dict) -> dict:
        """Stamp the record with an id, a UTC timestamp and the hash chain, then store it."""
        with self._lock:
            events = self.read()
            prev_hash = events[-1]["hash"] if events else ""
            record = {
                "event_id": str(uuid.uuid4()),
                "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
                **record,
                "prev_hash": prev_hash,
            }
            record["hash"] = digest(prev_hash, record)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            return record

    def verify(self) -> dict:
        """Recompute the chain. Returns ok, the number of events and the first broken index."""
        prev_hash = ""
        events = self.read()
        for index, event in enumerate(events):
            body = {k: v for k, v in event.items() if k != "hash"}
            if event["prev_hash"] != prev_hash or event["hash"] != digest(prev_hash, body):
                return {"ok": False, "events": len(events), "first_broken_index": index}
            prev_hash = event["hash"]
        return {"ok": True, "events": len(events), "first_broken_index": None}

    def query(self, db: str | None = None, reviewer: str | None = None, limit: int = 100):
        events = self.read()
        if db:
            events = [e for e in events if e["entry"]["db"] == db]
        if reviewer:
            events = [e for e in events if e["reviewer"]["name"] == reviewer]
        return events[-limit:][::-1]  # newest first

    def review_time(self, db: str) -> dict:
        """Decision counts and estimated active time for one database (T9.4, T9.5)."""
        events = [e for e in self.read() if e["entry"]["db"] == db]
        times = [datetime.fromisoformat(e["timestamp"]) for e in events]
        active = sum(
            gap
            for a, b in zip(times, times[1:], strict=False)
            if (gap := (b - a).total_seconds()) <= GAP_SECONDS
        )
        counts: dict[str, int] = {}
        for e in events:
            counts[e["action"]] = counts.get(e["action"], 0) + 1
        return {
            "db": db,
            "decisions": len(events),
            "by_action": counts,
            "reviewers": sorted({e["reviewer"]["name"] for e in events}),
            "first_decision_at": times[0].isoformat() if times else None,
            "last_decision_at": times[-1].isoformat() if times else None,
            "active_seconds": round(active),
        }
