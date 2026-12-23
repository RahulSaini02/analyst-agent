"""API tests for the ask, clarify, feedback and admin routes, with the fake analyst service."""

from fastapi.testclient import TestClient

from analyst.review.audit import AuditLog
from analyst.review.service import ReviewService
from apps.api.main import create_app
from tests.test_service import make_service


def client_for(tmp_path) -> TestClient:
  review = ReviewService(tmp_path / "layer", tmp_path / "profiles", AuditLog(tmp_path / "a.jsonl"))
  return TestClient(create_app(review, analyst=make_service(tmp_path)))


def test_ask_clarify_feedback_flow(tmp_path):
  client = client_for(tmp_path)
  assert client.get("/v1/analyst/databases").json()[0]["db_id"] == "shop"
  assert client.get("/v1/analyst/settings").json()["candidates"] == 3

  first = client.post("/v1/ask", json={"db_id": "shop", "question": "How many loans?"}).json()
  assert first["status"] == "clarify" and first["clarifying_question"]

  second = client.post(f"/v1/ask/{first['query_id']}/clarify", json={"answer": "active"}).json()
  assert second["status"] == "answered" and second["rows"] == [[3]] and not second["flagged"]

  ok = client.post(f"/v1/ask/{second['query_id']}/feedback", json={"value": 1})
  assert ok.status_code == 200
  assert client.post("/v1/ask/nope/feedback", json={"value": -1}).status_code == 404
  assert client.post("/v1/ask/nope/clarify", json={"answer": "x"}).status_code == 404
  assert client.post("/v1/ask/nope/skip").status_code == 404

  stats = client.get("/v1/admin/stats").json()
  assert stats["stats"]["thumbs_up"] == 1 and stats["clarifications"]["asked"] == 1
  assert len(client.get("/v1/admin/queries?limit=5").json()) == 2


def test_ask_validation(tmp_path):
  client = client_for(tmp_path)
  assert client.post("/v1/ask", json={"db_id": "nope", "question": "q"}).status_code == 404
  assert client.post("/v1/ask", json={"db_id": "shop", "question": ""}).status_code == 422
  assert client.post("/v1/ask", json={"db_id": "shop", "question": "  "}).status_code == 422


def test_skip_returns_flagged_answer(tmp_path):
  client = client_for(tmp_path)
  first = client.post("/v1/ask", json={"db_id": "shop", "question": "How many loans?"}).json()
  skipped = client.post(f"/v1/ask/{first['query_id']}/skip").json()
  assert skipped["status"] == "low_confidence" and skipped["flagged"]


def test_admin_evals_lists_runs(tmp_path):
  client = client_for(tmp_path)
  runs = client.get("/v1/admin/evals").json()
  assert runs and {"name", "accuracy", "answered_accuracy", "silent_wrong_rate"} <= set(runs[0])
