"""Eval summaries for the admin dashboard and the API: one row per run file, tuning split only.

Held-out questions are left out until the final run (T19). The dashboard never shows their
numbers, so it cannot be used to tune against them.

For each run: accuracy with a 95% interval (strict comparison, the headline), the BIRD-style set
accuracy when the records carry it, the silent-wrong rate, how many answers came back unflagged
and how many of those were right, cost from the price table, and latency.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from analyst.observability.pricing import cost_usd
from evals.runners.curve import coverage_curve, silent_wrong
from evals.runners.judge import adjudicate, judgement_path, read_judgements
from evals.runners.records import EvalRecord, read_records
from evals.runners.report import percentile, wilson_interval
from evals.runners.split import load_split

REPORTS_DIR = Path(__file__).parents[1] / "reports"
SKIP = ("planner_recall", "gold_selfcheck")

LABELS = {
  "baseline_a": "A: schema only",
  "baseline_b": "B: schema + BIRD hint",
  "baseline_c": "C: schema + semantic layer",
  "baseline_c2": "C2: layer + hint",
  "baseline_c3": "C3: retrieved lean layer",
  "agent_t11": "T11: loop, planner advice",
  "agent_noplan": "Loop, no planner",
  "agent_tables": "Loop, planner tables only",
  "agent_p2": "Loop, planner v2",
  "agent_d": "D: loop + critic (planner tables)",
  "agent_d_noplan": "D: loop + critic",
  "agent_d_hint": "D + hint on every question",
  "agent_e": "E: D + clarification",
  "agent_v1": "V1: v2 writer, one candidate",
  "agent_v": "V: 5 candidates + vote",
  "agent_v_hint": "V + hint on every question",
  "agent_f": "F: vote, ask first when unsure",
  "agent_f_sim": "F: vote, ask first (from V and V+hint)",
  "agent_vu": "VU: vote, flag unless all agree (deployed)",
}

_STEM = re.compile(r"^(?P<cond>.+?)(?:_v\d+)?(?:__(?P<tag>.+))?$")


def condition_of(stem: str) -> tuple[str, str]:
  """(condition, tag) from a records file stem such as baseline_b_v2__haiku55."""
  match = _STEM.match(stem)
  if match is None:
    return stem, ""
  return match.group("cond"), match.group("tag") or ""


@dataclass(frozen=True)
class RunSummary:
  name: str
  condition: str
  label: str
  tag: str
  model: str
  prompt_version: str
  n: int
  correct: int
  accuracy: float
  accuracy_low: float
  accuracy_high: float
  set_accuracy: float | None
  silent_wrong_rate: float
  answered: int  # returned with no uncertainty flag
  answered_correct: int
  answered_accuracy: float | None
  coverage: float  # answered / n
  clarified: int
  cost_usd: float | None
  cost_per_question: float | None
  median_latency_s: float
  updated: str
  # LLM-judge adjudication of mismatches (evals/runners/judge.py); None when the run is not judged.
  # Unverified until a person labels the calibration sample.
  adjudicated_accuracy: float | None = None
  adjudicated_answered_accuracy: float | None = None
  judged: int = 0

  def to_dict(self) -> dict:
    return asdict(self)


def tuning_records(path: Path) -> list[EvalRecord]:
  tuning = set(load_split().tuning)
  return [r for r in read_records(path) if r.db_id in tuning]


def _cost(records: list[EvalRecord]) -> float | None:
  total, known = 0.0, False
  for r in records:
    if not r.model:
      continue
    cost = cost_usd(
      r.model, r.input_tokens, r.output_tokens, r.cache_read_tokens, r.cache_write_tokens
    )
    if cost is not None:
      total, known = total + cost, True
  return total if known else None


def summarize(
  name: str, records: list[EvalRecord], updated: str = "", judgements: dict | None = None
) -> RunSummary:
  condition, tag = condition_of(name)
  n = len(records)
  correct = sum(r.match for r in records)
  low, high = wilson_interval(correct, n)
  with_set = [r for r in records if r.set_match is not None]
  sw = silent_wrong(records)
  unflagged = [r for r in records if r.outcome in ("", "answered")]
  answered_correct = sum(r.match for r in unflagged)
  cost = _cost(records)
  latencies = [r.latency_s for r in records]
  adj = adjudicate(records, judgements) if judgements else None
  return RunSummary(
    name=name,
    condition=condition,
    label=LABELS.get(condition, condition),
    tag=tag,
    model=next((r.model for r in records if r.model), ""),
    prompt_version=next((r.prompt_version for r in records if r.prompt_version), ""),
    n=n,
    correct=correct,
    accuracy=correct / n if n else 0.0,
    accuracy_low=low,
    accuracy_high=high,
    set_accuracy=(
      sum(bool(r.set_match) for r in with_set) / len(with_set)
      if with_set and len(with_set) == n
      else None
    ),
    silent_wrong_rate=sw.rate,
    answered=len(unflagged),
    answered_correct=answered_correct,
    answered_accuracy=answered_correct / len(unflagged) if unflagged else None,
    coverage=len(unflagged) / n if n else 0.0,
    clarified=sum(r.clarified for r in records),
    cost_usd=cost,
    cost_per_question=cost / n if cost is not None and n else None,
    median_latency_s=percentile(latencies, 50) if latencies else 0.0,
    updated=updated,
    adjudicated_accuracy=adj.accuracy if adj else None,
    adjudicated_answered_accuracy=adj.answered_accuracy if adj else None,
    judged=adj.judged if adj else 0,
  )


def run_files(reports_dir: Path = REPORTS_DIR) -> list[Path]:
  return sorted(
    p
    for p in reports_dir.glob("*.jsonl")
    if not any(p.name.startswith(s) for s in SKIP) and not p.name.endswith(".judged.jsonl")
  )


def summaries(reports_dir: Path = REPORTS_DIR) -> list[RunSummary]:
  out = []
  for path in run_files(reports_dir):
    try:
      records = tuning_records(path)
    except (TypeError, ValueError):
      continue  # not an eval records file
    if not records:
      continue
    updated = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="minutes")
    judgements = read_judgements(judgement_path(path))
    out.append(summarize(path.stem, records, updated, judgements))
  return out


def breakdown(records: list[EvalRecord], key: str) -> list[dict]:
  """Accuracy per database or per difficulty."""
  groups: dict[str, list[EvalRecord]] = {}
  for r in records:
    groups.setdefault(getattr(r, key), []).append(r)
  rows = []
  for value, group in sorted(groups.items()):
    correct = sum(r.match for r in group)
    low, high = wilson_interval(correct, len(group))
    rows.append(
      {
        key: value,
        "n": len(group),
        "accuracy": correct / len(group),
        "low": low,
        "high": high,
      }
    )
  return rows


def curve_points(records: list[EvalRecord]) -> list[dict]:
  """The coverage-accuracy curve as plain dicts (empty for runs without confidence)."""
  return [
    {
      "threshold": p.threshold,
      "coverage": p.coverage,
      "accuracy": p.accuracy,
      "answered": p.answered,
    }
    for p in coverage_curve(records)
  ]
