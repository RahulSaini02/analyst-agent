"""Streamlit page tests (AppTest): the pages run end to end with the fake analyst service."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

import apps.ui.common as common
from analyst.observability.usage import QueryLog, UsageStore
from tests.test_service import make_service

VIEWS = Path(__file__).parents[1] / "apps/ui/views"


def test_ask_page_asks_back_then_answers(tmp_path, monkeypatch):
  svc = make_service(tmp_path)
  monkeypatch.setattr(common, "get_service", lambda: svc)
  at = AppTest.from_file(str(VIEWS / "ask.py"), default_timeout=30).run()
  assert not at.exception
  assert at.title[0].value == "Ask your data"

  at.chat_input[0].set_value("How many loans?").run()
  assert not at.exception
  assert any("Before I answer" in info.value for info in at.info)

  at.chat_input[0].set_value("Only active loans").run()
  assert not at.exception
  assert any("There are 3 loans." in md.value for md in at.markdown)
  assert len(at.dataframe) == 1
  rows = svc.store.recent(10)
  assert {r["status"] for r in rows} == {"clarify", "answered"}


def test_ask_page_skip_button_returns_flagged_answer(tmp_path, monkeypatch):
  svc = make_service(tmp_path)
  monkeypatch.setattr(common, "get_service", lambda: svc)
  at = AppTest.from_file(str(VIEWS / "ask.py"), default_timeout=30).run()
  at.chat_input[0].set_value("How many loans?").run()
  skip = next(b for b in at.button if b.label.startswith("Skip the question"))
  skip.click().run()
  assert not at.exception
  assert svc.store.recent(1)[0]["status"] == "low_confidence"


def test_admin_page_renders_usage_evals_and_log(tmp_path, monkeypatch):
  store = UsageStore(tmp_path / "usage.sqlite")
  store.record(QueryLog("formula_1", "Who won?", "answered", cost_usd=0.03, latency_s=5.0))
  store.record(QueryLog("formula_1", "How many?", "clarify", cost_usd=0.02, latency_s=4.0))
  monkeypatch.setattr(common, "get_store", lambda: store)
  at = AppTest.from_file(str(VIEWS / "admin.py"), default_timeout=60).run()
  assert not at.exception
  assert at.title[0].value == "Admin dashboard"
  labels = [m.label for m in at.metric]
  assert "Questions" in labels and "Accuracy on answered" in labels


def test_admin_page_without_usage_shows_hint(tmp_path, monkeypatch):
  monkeypatch.setattr(common, "get_store", lambda: UsageStore(tmp_path / "empty.sqlite"))
  at = AppTest.from_file(str(VIEWS / "admin.py"), default_timeout=60).run()
  assert not at.exception
  assert any("No questions yet" in i.value for i in at.info)


def test_flagged_answer_offers_a_refine_form(tmp_path, monkeypatch):
  svc = make_service(tmp_path, mode="flag_ask")
  monkeypatch.setattr(common, "get_service", lambda: svc)
  at = AppTest.from_file(str(VIEWS / "ask.py"), default_timeout=30).run()
  at.chat_input[0].set_value("How many loans?").run()
  assert not at.exception
  assert any("Not all candidate queries agreed" in i.value for i in at.info)
  at.text_input[0].set_value("Only active loans")
  next(b for b in at.button if b.label == "Refine the answer").click().run()
  assert not at.exception
  statuses = [r["status"] for r in svc.store.recent(10)]
  assert statuses.count("answered") == 1 and statuses.count("low_confidence") == 1
