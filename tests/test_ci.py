"""Tests for the CI pieces (T17): response cache, subset choice and the gate."""

import json
import threading
from dataclasses import asdict

import pytest

from analyst.llm.client import Completion
from analyst.llm.response_cache import CachedClient, CacheMiss
from evals.runners.records import EvalRecord
from scripts.ci_gate import gate


class CountingModel:
  model, max_tokens, thinking, effort = "fake-model", 100, {"type": "adaptive"}, "medium"

  def __init__(self):
    self.calls = 0
    self.lock = threading.Lock()

  def complete(self, system, user, prefix=""):
    with self.lock:
      self.calls += 1
      n = self.calls
    return Completion(f"SELECT {n};", 10, 2, 0.1, "fake-model")


def test_cache_records_then_replays_each_sample(tmp_path):
  model = CountingModel()
  first = CachedClient(model, tmp_path)
  texts = [first.complete("sys", "q", prefix="p").text for _ in range(3)]
  assert texts == ["SELECT 1;", "SELECT 2;", "SELECT 3;"] and model.calls == 3

  replay = CachedClient(model, tmp_path, read_only=True)
  assert [replay.complete("sys", "q", prefix="p").text for _ in range(3)] == texts
  assert model.calls == 3 and replay.hits == 3  # no new calls
  with pytest.raises(CacheMiss):
    replay.complete("sys", "q", prefix="p")  # a 4th sample was never recorded
  with pytest.raises(CacheMiss):
    replay.complete("sys", "a changed prompt", prefix="p")


def test_cache_key_changes_with_settings(tmp_path):
  model = CountingModel()
  client = CachedClient(model, tmp_path)
  key = client.key("s", "u", "p")
  model.effort = "high"
  assert client.key("s", "u", "p") != key


def write_records(path, matches):
  path.write_text(
    "\n".join(
      json.dumps(asdict(EvalRecord(i, "formula_1", "simple", "SELECT 1", m, None, None, 1, 0, 0)))
      for i, m in enumerate(matches)
    )
    + "\n"
  )


def test_gate_passes_and_fails_on_the_floor(tmp_path):
  (tmp_path / "base.json").write_text(json.dumps({"accuracy": 0.8, "max_drop": 0.1, "run": "x"}))
  (tmp_path / "subset.json").write_text(json.dumps({"question_ids": list(range(10))}))
  ok, bad = tmp_path / "ok.jsonl", tmp_path / "bad.jsonl"
  write_records(ok, [True] * 7 + [False] * 3)  # 70%: exactly on the floor
  write_records(bad, [True] * 6 + [False] * 4)
  assert gate(ok, tmp_path / "base.json", tmp_path / "subset.json") == 0
  assert gate(bad, tmp_path / "base.json", tmp_path / "subset.json") == 1
  short = tmp_path / "short.jsonl"
  write_records(short, [True] * 5)
  assert gate(short, tmp_path / "base.json", tmp_path / "subset.json") == 1
