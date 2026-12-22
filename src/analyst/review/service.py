"""Review logic with no web framework in it: list entries, show evidence, record decisions.

The FastAPI app and any other client (a CLI, a notebook, a client's own tool) call this.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path
from typing import Literal

import yaml

from analyst.review.audit import AuditLog, canonical
from analyst.semantic.draft import to_yaml
from analyst.semantic.model import Table

ROOT = Path(__file__).resolve().parents[3]
STATUS = {
    "llm_draft": "unreviewed",
    "schema": "unreviewed",
    "human_approved": "approved",
    "human_rejected": "rejected",
}
EDITABLE = {
    "table": {"description", "confidence"},
    "column": {"description", "values", "notes", "confidence"},
    "metric": {"description", "sql", "confidence"},
}
CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}
Action = Literal["accept", "edit", "reject"]
MAX_BULK = 500
# An AI assistant may propose edits. They are audited under its own name and the entry goes back
# to "llm_draft" (unreviewed), so a human still has to accept the fix. It can never approve.
AI_ROLE = "ai_assistant"


class ReviewError(Exception):
    """Base class; the API turns the subclasses into HTTP errors."""


class NotFound(ReviewError):
    pass


class Conflict(ReviewError):
    pass


class Invalid(ReviewError):
    pass


def version_of(entry: dict) -> str:
    """Short fingerprint of an entry, so a decision on a stale copy is refused."""
    return hashlib.sha256(canonical(entry).encode()).hexdigest()[:12]


TABLE_FIELDS = ("table", "description", "confidence", "source")


def view(kind: str, data: dict) -> dict:
    """What a reviewer decides on. A table entry is only its own text, not its columns."""
    return {k: data[k] for k in TABLE_FIELDS} if kind == "table" else data


class ReviewService:
    def __init__(self, layer_dir: Path, profiles_dir: Path, audit: AuditLog):
        self.layer_dir = Path(layer_dir)
        self.profiles_dir = Path(profiles_dir)
        self.audit = audit
        self._profiles: dict[str, dict] = {}

    @classmethod
    def from_env(cls) -> ReviewService:
        env = os.environ.get
        return cls(
            Path(env("REVIEW_LAYER_DIR", ROOT / "semantic_layer")),
            Path(env("REVIEW_PROFILES_DIR", ROOT / "data/profiles")),
            AuditLog(Path(env("REVIEW_AUDIT_PATH", ROOT / "audit/review_log.jsonl"))),
        )

    # ---- reading -------------------------------------------------------------------------

    def _table_path(self, db: str, table: str) -> Path:
        if not (db.isidentifier() and table.isidentifier()):  # blocks "../" in a URL
            raise NotFound(f"{db}.{table}")
        return self.layer_dir / db / f"{table}.yaml"

    def _load(self, db: str, table: str) -> Table:
        path = self._table_path(db, table)
        if not path.exists():
            raise NotFound(f"{db}.{table}")
        return Table(**yaml.safe_load(path.read_text()))

    def _tables(self, db: str) -> list[Table]:
        folder = self.layer_dir / db
        if not folder.is_dir() or not db.isidentifier():
            raise NotFound(db)
        return [Table(**yaml.safe_load(p.read_text())) for p in sorted(folder.glob("*.yaml"))]

    def _profile(self, db: str) -> dict:
        if db not in self._profiles:
            path = self.profiles_dir / f"{db}.json"
            self._profiles[db] = json.loads(path.read_text()) if path.exists() else {"tables": {}}
        return self._profiles[db]

    @staticmethod
    def _entries_of(table: Table):
        yield "table", table.table, table
        for name, column in table.columns.items():
            yield "column", name, column
        for metric in table.metrics:
            yield "metric", metric.name, metric

    def _summary(self, table: Table, kind: str, name: str, obj) -> dict:
        data = view(kind, obj.model_dump(mode="json"))
        flags = []
        if kind == "column":
            profiled = {
                c["column"]: c for c in self._profile(table.database)["tables"].get(table.table, [])
            }
            flags = [f["flag"] for f in profiled.get(name, {}).get("flags", [])]
        return {
            "db": table.database,
            "table": table.table,
            "kind": kind,
            "name": name,
            "status": STATUS[obj.source],
            "confidence": obj.confidence,
            "source": obj.source,
            "description": obj.description,
            "profile_flags": flags,
            "version": version_of(data),
        }

    def databases(self) -> list[dict]:
        out = []
        for folder in sorted(p for p in self.layer_dir.iterdir() if p.is_dir()):
            counts = {"unreviewed": 0, "approved": 0, "rejected": 0}
            for table in self._tables(folder.name):
                for _, _, obj in self._entries_of(table):
                    counts[STATUS[obj.source]] += 1
            out.append({"db": folder.name, "tables": len(list(folder.glob("*.yaml"))), **counts})
        return out

    def entries(self, db, status=None, confidence=None, table=None, kind=None) -> list[dict]:
        rows = []
        for t in self._tables(db):
            if table and t.table != table:
                continue
            for k, name, obj in self._entries_of(t):
                row = self._summary(t, k, name, obj)
                if status and row["status"] != status:
                    continue
                if confidence and row["confidence"] != confidence:
                    continue
                if kind and k != kind:
                    continue
                rows.append(row)
        rows.sort(
            key=lambda r: (CONFIDENCE_ORDER[r["confidence"]], r["table"], r["kind"], r["name"])
        )
        return rows

    def _find(self, table: Table, kind: str, name: str):
        for k, n, obj in self._entries_of(table):
            if (k, n) == (kind, name):
                return obj
        raise NotFound(f"{table.database}.{table.table} {kind} {name}")

    def entry(self, db: str, table: str, kind: str, name: str) -> dict:
        """The AI draft plus the data evidence a human needs to confirm it."""
        t = self._load(db, table)
        obj = self._find(t, kind, name)
        detail = self._summary(t, kind, name, obj) | {
            "draft": view(kind, obj.model_dump(mode="json"))
        }
        evidence: dict = {}
        profile = self._profile(db)["tables"].get(table, [])
        if kind == "column":
            evidence = next((c for c in profile if c["column"] == name), {})
        elif kind == "table":
            evidence = {
                "row_count": profile[0]["row_count"] if profile else None,
                "columns": [c["column"] for c in profile],
            }
        detail["evidence"] = evidence
        return detail

    # ---- deciding ------------------------------------------------------------------------

    def decide(
        self,
        *,
        reviewer: dict,
        db: str,
        table: str,
        kind: str,
        name: str,
        action: Action,
        expected_version: str,
        changes: dict | None = None,
        note: str = "",
        client: str = "api",
        bulk_id: str | None = None,
    ) -> dict:
        if not reviewer.get("name", "").strip():
            raise Invalid("reviewer name is required")
        if action not in ("accept", "edit", "reject"):
            raise Invalid(f"unknown action {action!r}")
        if kind not in EDITABLE:
            raise Invalid(f"unknown kind {kind!r}")
        changes = changes or {}
        is_ai = reviewer.get("role") == AI_ROLE
        if is_ai and action != "edit":
            raise Invalid("an AI assistant can only propose edits, not accept or reject")
        if action != "edit" and changes:
            raise Invalid("changes are only allowed with action 'edit'")
        if action == "edit" and not changes:
            raise Invalid("action 'edit' needs at least one change")
        if bad := set(changes) - EDITABLE[kind]:
            raise Invalid(f"cannot edit {sorted(bad)} on a {kind}")

        t = self._load(db, table)
        obj = self._find(t, kind, name)
        full_before = obj.model_dump(mode="json")
        before = view(kind, full_before)
        if version_of(before) != expected_version:
            raise Conflict("this entry changed since you loaded it; reload and review again")

        if is_ai:
            source = "llm_draft"
        else:
            source = "human_rejected" if action == "reject" else "human_approved"
        try:
            new = type(obj)(**{**full_before, **changes, "source": source})
        except ValueError as error:  # pydantic's ValidationError subclasses ValueError
            raise Invalid(str(error)) from error
        full_after = new.model_dump(mode="json")
        after = view(kind, full_after)

        if kind == "table":
            t = Table(
                **{
                    **t.model_dump(),
                    **{k: full_after[k] for k in EDITABLE["table"]},
                    "source": source,
                }
            )
        elif kind == "column":
            t.columns[name] = new
        else:
            t.metrics = [new if m.name == name else m for m in t.metrics]

        path = self._table_path(db, table)
        tmp = path.with_suffix(".yaml.tmp")
        tmp.write_text(to_yaml(t))
        event = self.audit.append(
            {
                "reviewer": {k: reviewer.get(k) for k in ("name", "id", "role")},
                "action": action,
                "entry": {"db": db, "table": table, "kind": kind, "name": name},
                "before": before,
                "after": after,
                "version_before": expected_version,
                "version_after": version_of(after),
                "note": note,
                "client": client,
                "bulk_id": bulk_id,
            }
        )
        tmp.replace(path)  # last, so a failed audit write never changes the layer
        return event

    def decide_many(
        self,
        *,
        reviewer: dict,
        items: list[dict],
        action: Action,
        note: str = "",
        client: str = "api",
    ) -> dict:
        """Accept or reject many entries at once (never edit).

        Each entry is decided and audited on its own, tied together by one bulk_id. An entry
        that is stale or missing is reported and skipped; the others still go through.
        """
        if action not in ("accept", "reject"):
            raise Invalid("bulk decisions can only accept or reject")
        if not items or len(items) > MAX_BULK:
            raise Invalid(f"send between 1 and {MAX_BULK} entries")
        if not reviewer.get("name", "").strip():
            raise Invalid("reviewer name is required")
        bulk_id = str(uuid.uuid4())
        results = []
        for item in items:
            ref = {k: item[k] for k in ("db", "table", "kind", "name")}
            try:
                self.decide(
                    reviewer=reviewer,
                    **ref,
                    action=action,
                    expected_version=item["expected_version"],
                    note=note,
                    client=client,
                    bulk_id=bulk_id,
                )
                results.append({**ref, "ok": True, "error": None})
            except ReviewError as error:
                results.append({**ref, "ok": False, "error": f"{type(error).__name__}: {error}"})
        done = sum(r["ok"] for r in results)
        return {
            "bulk_id": bulk_id,
            "total": len(results),
            "succeeded": done,
            "failed": len(results) - done,
            "results": results,
        }
