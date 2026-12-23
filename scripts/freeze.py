"""Freeze the deployed setup before the held-out run (T19.1), and check it is unchanged.

Usage:
  uv run python -m scripts.freeze --write    # record evals/config/frozen.json
  uv run python -m scripts.freeze            # check: exit 1 if anything changed since

Frozen: the agent config (agent_vu), the model, the thresholds, and a SHA-256 of every prompt file
the deployed agent and the layer process use. Re-freezing after looking at held-out results would
break the holdout, so --write refuses to overwrite unless --force is given.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from analyst.agents.factory import AGENT_CONFIGS
from analyst.service.analyst import DEFAULT_CONFIG, DEFAULT_MODEL, DEFAULT_NARRATOR_MODEL

ROOT = Path(__file__).parents[1]
FROZEN = ROOT / "evals/config/frozen.json"
PROMPTS = ["sql_writer_v2", "clarify_v1", "narrator_v1", "semantic_draft_v1"]
FILES = ["evals/config/split.json", "semantic_layer/sensitivity.yaml"]


def snapshot() -> dict:
  def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

  return {
    "config": asdict(AGENT_CONFIGS[DEFAULT_CONFIG]),
    "model": DEFAULT_MODEL,
    "narrator_model": DEFAULT_NARRATOR_MODEL,
    "prompts": {p: digest(ROOT / f"src/analyst/prompts/{p}.md") for p in PROMPTS},
    "files": {f: digest(ROOT / f) for f in FILES},
    "layer_process": "draft with semantic_draft_v1, then human review in the review UI",
  }


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  parser.add_argument("--write", action="store_true")
  parser.add_argument("--force", action="store_true")
  args = parser.parse_args()
  current = snapshot()
  if args.write:
    if FROZEN.exists() and not args.force:
      sys.exit(f"{FROZEN} exists; pass --force only if no held-out result has been seen")
    payload = {"frozen_at": datetime.now(UTC).isoformat(timespec="seconds"), **current}
    FROZEN.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"frozen: {FROZEN}")
    return
  if not FROZEN.exists():
    sys.exit("nothing frozen yet: run with --write")
  frozen = json.loads(FROZEN.read_text(encoding="utf-8"))
  changed = [key for key in current if frozen.get(key) != current[key]]
  if changed:
    print(f"CHANGED since {frozen['frozen_at']}: {', '.join(changed)}")
    sys.exit(1)
  print(f"unchanged since {frozen['frozen_at']}")


if __name__ == "__main__":
  main()
