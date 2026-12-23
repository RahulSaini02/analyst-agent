"""REST API: ask the analyst, review the semantic layer (T9), and read admin stats.

Run: uv run uvicorn apps.api.main:app. Interactive docs are served at /docs. Set REVIEW_API_KEY to
require an X-API-Key header on every route except /v1/health. Reviewer identity comes in the
request body; behind a real login, derive it from the token.

The analyst service (model clients, database contexts) is built on the first /v1/ask call, so the
review routes start fast and work without an API key for the model.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import asdict
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

from analyst.review.service import Conflict, Invalid, NotFound, ReviewService
from analyst.service.analyst import AnalystService
from evals.runners import dashboard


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


class AskIn(BaseModel):
    db_id: str = Field(examples=["formula_1"])
    question: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
    user_name: str | None = None


class ClarifyIn(BaseModel):
    answer: str = Field(min_length=1, max_length=2000)


class FeedbackIn(BaseModel):
    value: Literal[1, -1] = Field(description="1 helpful, -1 wrong")
    note: str = Field("", max_length=2000)


def create_app(
    service: ReviewService | None = None, analyst: AnalystService | None = None
) -> FastAPI:
    app = FastAPI(title="Data analyst agent API", version="1.1.0")
    svc = service or ReviewService.from_env()
    state: dict[str, AnalystService] = {"analyst": analyst} if analyst is not None else {}

    def get_analyst() -> AnalystService:
        if "analyst" not in state:
            state["analyst"] = AnalystService.from_env()
        return state["analyst"]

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

    # ---- analyst -------------------------------------------------------------------------

    def answer_json(answer) -> dict:
        data = asdict(answer)
        data["flagged"] = answer.flagged
        return data

    @app.get("/v1/analyst/databases", dependencies=guard)
    def analyst_databases():
        """Databases the agent can answer questions about, with their tables."""
        return get_analyst().databases()

    @app.get("/v1/analyst/settings", dependencies=guard)
    def analyst_settings():
        """Model, number of candidates, confidence threshold and prompt version in use."""
        return get_analyst().settings()

    @app.post("/v1/ask", dependencies=guard)
    def ask(body: AskIn):
        """Ask a question. status 'clarify' means the agent asks back: answer it with
        /v1/ask/{query_id}/clarify, or skip it with /v1/ask/{query_id}/skip."""
        try:
            answer = get_analyst().ask(
                body.db_id, body.question, session_id=body.session_id, user_name=body.user_name
            )
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return answer_json(answer)

    @app.post("/v1/ask/{query_id}/clarify", dependencies=guard)
    def clarify(query_id: str, body: ClarifyIn):
        """Answer the agent's clarifying question; the agent runs again with the answer."""
        try:
            return answer_json(get_analyst().clarify(query_id, body.answer))
        except KeyError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/v1/ask/{query_id}/skip", dependencies=guard)
    def skip(query_id: str):
        """Skip the clarifying question and get the best attempt, flagged low confidence."""
        try:
            return answer_json(get_analyst().answer_anyway(query_id))
        except KeyError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/v1/ask/{query_id}/feedback", dependencies=guard)
    def feedback(query_id: str, body: FeedbackIn):
        """Thumbs up (1) or down (-1) on an answer, with an optional note."""
        if not get_analyst().feedback(query_id, body.value, body.note):
            raise HTTPException(404, f"unknown query {query_id!r}")
        return {"ok": True}

    # ---- admin ---------------------------------------------------------------------------

    @app.get("/v1/admin/stats", dependencies=guard)
    def admin_stats(days: int | None = Query(None, ge=1, le=3650)):
        """Usage totals: questions, outcomes, feedback, cost and latency."""
        store = get_analyst().store
        return {
            "stats": store.stats(days),
            "by_database": store.by_database(),
            "clarifications": store.clarification_outcomes(),
        }

    @app.get("/v1/admin/queries", dependencies=guard)
    def admin_queries(
        limit: int = Query(100, ge=1, le=1000),
        db_id: str | None = None,
        status: str | None = None,
    ):
        """Recent questions, newest first."""
        return get_analyst().store.recent(limit, db_id=db_id, status=status)

    @app.get("/v1/admin/evals", dependencies=guard)
    def admin_evals():
        """One summary per eval run, tuning questions only (held-out stays sealed until T19)."""
        return [s.to_dict() for s in dashboard.summaries()]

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
