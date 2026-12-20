"""REST API for the semantic layer review (T9). Run: uv run uvicorn apps.api.main:app

Interactive docs are served at /docs. Set REVIEW_API_KEY to require an X-API-Key header.
Reviewer identity comes in the request body; behind a real login, derive it from the token.
"""

from __future__ import annotations

import os
import secrets
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

from analyst.review.service import Conflict, Invalid, NotFound, ReviewService


class Reviewer(BaseModel):
    name: str = Field(min_length=1, examples=["Rahul Saini"])
    id: str | None = Field(None, description="Email or employee id", examples=["rahul@example.com"])
    role: str | None = Field(None, examples=["data steward"])


class DecisionIn(BaseModel):
    reviewer: Reviewer
    db: str
    table: str
    kind: Literal["table", "column", "metric"]
    name: str = Field(description="Column or metric name; the table name when kind is 'table'")
    action: Literal["accept", "edit", "reject"]
    expected_version: str = Field(description="The `version` of the entry you reviewed")
    changes: dict[str, Any] | None = Field(None, description="Only with action 'edit'")
    note: str = ""
    client: str = Field("api", description="Which tool sent this, for the audit trail")


class BulkItem(BaseModel):
    db: str
    table: str
    kind: Literal["table", "column", "metric"]
    name: str
    expected_version: str


class BulkDecisionIn(BaseModel):
    reviewer: Reviewer
    items: list[BulkItem] = Field(min_length=1, max_length=500)
    action: Literal["accept", "reject"]
    note: str = ""
    client: str = "api"


def create_app(service: ReviewService | None = None) -> FastAPI:
    app = FastAPI(title="Semantic layer review API", version="1.0.0")
    svc = service or ReviewService.from_env()

    def require_key(x_api_key: str | None = Header(None)) -> None:
        wanted = os.environ.get("REVIEW_API_KEY")
        if wanted and not secrets.compare_digest(x_api_key or "", wanted):
            raise HTTPException(401, "missing or wrong X-API-Key")

    guard = [Depends(require_key)]

    def call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except NotFound as e:
            raise HTTPException(404, f"not found: {e}") from e
        except Conflict as e:
            raise HTTPException(409, str(e)) from e
        except Invalid as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/v1/health")
    def health():
        return {"ok": True}

    @app.get("/v1/databases", dependencies=guard)
    def databases():
        """Every database with how many entries are unreviewed, approved and rejected."""
        return call(svc.databases)

    @app.get("/v1/databases/{db}/entries", dependencies=guard)
    def entries(
        db: str,
        status: Literal["unreviewed", "approved", "rejected"] | None = None,
        confidence: Literal["low", "medium", "high"] | None = None,
        table: str | None = None,
        kind: Literal["table", "column", "metric"] | None = None,
    ):
        """Reviewable entries, lowest confidence first."""
        return call(svc.entries, db, status, confidence, table, kind)

    @app.get("/v1/databases/{db}/tables/{table}/entries/{kind}/{name}", dependencies=guard)
    def entry(db: str, table: str, kind: Literal["table", "column", "metric"], name: str):
        """One entry: the AI draft and the data evidence (types, null rate, top values, samples)."""
        return call(svc.entry, db, table, kind, name)

    @app.post("/v1/decisions", dependencies=guard, status_code=201)
    def decide(body: DecisionIn):
        """Accept, edit or reject one entry. Writes the layer and appends to the audit log."""
        data = body.model_dump()
        data["reviewer"] = body.reviewer.model_dump()
        return call(svc.decide, **data)

    @app.post("/v1/decisions/bulk", dependencies=guard)
    def decide_bulk(body: BulkDecisionIn):
        """Accept or reject up to 500 entries. One audit event per entry, linked by bulk_id.

        Stale or missing entries are skipped and listed in `results`; the rest are applied.
        """
        return call(
            svc.decide_many,
            reviewer=body.reviewer.model_dump(),
            items=[i.model_dump() for i in body.items],
            action=body.action,
            note=body.note,
            client=body.client,
        )

    @app.get("/v1/audit", dependencies=guard)
    def audit(
        db: str | None = None, reviewer: str | None = None, limit: int = Query(100, ge=1, le=1000)
    ):
        """Audit events, newest first."""
        return svc.audit.query(db, reviewer, limit)

    @app.get("/v1/audit/verify", dependencies=guard)
    def verify():
        """Recompute the hash chain; ok=false means the log was edited."""
        return svc.audit.verify()

    @app.get("/v1/databases/{db}/review-time", dependencies=guard)
    def review_time(db: str):
        """Decision counts and estimated active review time for one database."""
        return svc.audit.review_time(db)

    return app


app = create_app()
