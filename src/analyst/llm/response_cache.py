"""Response cache for evals (T17.2): an unchanged prompt does not call the model again.

The key is a hash of everything that shapes the reply: model, max tokens, thinking, effort,
system prompt, cached prefix and the user text. A changed prompt, model or setting is a new key,
so it calls the model; anything unchanged replays from disk.

Sampling matters for the vote agent: it sends the same prompt 5 times and needs 5 different
replies. So each key stores a list of replies, and the n-th identical call in one run gets the
n-th stored reply (recorded the first time). Replay then reproduces the same 5 candidates.

read_only=True never calls the model: a missing reply raises CacheMiss. CI uses that to replay a
recorded run for free and to fail loudly when a prompt changed and nobody recorded it.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

from analyst.llm.client import Completion


class CacheMiss(RuntimeError):
  pass


class CachedClient:
  def __init__(self, inner, cache_dir: Path, *, read_only: bool = False):
    self.inner = inner
    self.cache_dir = Path(cache_dir)
    self.read_only = read_only
    self.model = getattr(inner, "model", "")
    self._seen: dict[str, int] = defaultdict(int)  # key -> identical calls so far in this run
    self._lock = threading.Lock()
    self.hits = self.misses = 0

  def key(self, system: str, user: str, prefix: str) -> str:
    shape = {
      "model": getattr(self.inner, "model", ""),
      "max_tokens": getattr(self.inner, "max_tokens", None),
      "thinking": getattr(self.inner, "thinking", None),
      "effort": getattr(self.inner, "effort", None),
      "system": system,
      "prefix": prefix,
      "user": user,
    }
    return hashlib.sha256(json.dumps(shape, sort_keys=True, default=str).encode()).hexdigest()

  def _path(self, key: str) -> Path:
    return self.cache_dir / key[:2] / f"{key}.json"

  def complete(self, system: str, user: str, prefix: str = "") -> Completion:
    key = self.key(system, user, prefix)
    path = self._path(key)
    with self._lock:
      index = self._seen[key]
      self._seen[key] += 1
      stored = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
      if index < len(stored):
        self.hits += 1
        return Completion(**stored[index])
      if self.read_only:
        raise CacheMiss(f"no recorded reply {index} for prompt {key[:12]} (prompt changed?)")
      self.misses += 1
    completion = self.inner.complete(system, user, prefix=prefix)
    with self._lock:
      stored = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
      stored.append(asdict(completion))
      path.parent.mkdir(parents=True, exist_ok=True)
      path.write_text(json.dumps(stored, indent=1), encoding="utf-8")
    return completion

  def converse(self, *args, **kwargs):  # tool-use turns are not cached (the planner is off)
    if self.read_only:
      raise CacheMiss("tool-use turns are not cached")
    return self.inner.converse(*args, **kwargs)
