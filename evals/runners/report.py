"""The eval report (T4.5): accuracy, cost and latency, tuning and held-out shown separately.

Pure functions over EvalRecord lists, so they test offline. Held-out numbers are aggregates
only: this module never lists held-out question ids, SQL or errors (rule: do not read
held-out failures before the final run, T19).
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from evals.runners.records import EvalRecord
from evals.runners.split import Split

Z95 = 1.96


def wilson_interval(successes: int, n: int, z: float = Z95) -> tuple[float, float]:
    """95% Wilson score interval for a proportion. Behaves at 0%, 100% and small n."""
    if n == 0:
        return (0.0, 0.0)
    p = successes / n
    denom = 1 + z**2 / n
    centre = (p + z**2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile, q in [0, 100]. 0.0 for an empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


@dataclass(frozen=True)
class Prices:
    """USD per million tokens. Passed in by the caller, never guessed here."""

    input_per_m: float
    output_per_m: float


@dataclass(frozen=True)
class GroupStats:
    n: int
    matched: int
    errored: int  # predicted SQL failed to run
    input_tokens: int
    output_tokens: int
    latency_mean: float
    latency_p50: float
    latency_p95: float

    @property
    def accuracy(self) -> float:
        return self.matched / self.n if self.n else 0.0

    @property
    def ci(self) -> tuple[float, float]:
        return wilson_interval(self.matched, self.n)

    def cost(self, prices: Prices | None) -> float | None:
        if prices is None:
            return None
        return (
            self.input_tokens * prices.input_per_m + self.output_tokens * prices.output_per_m
        ) / 1_000_000


def group_stats(records: list[EvalRecord]) -> GroupStats:
    lat = [r.latency_s for r in records]
    return GroupStats(
        n=len(records),
        matched=sum(r.match for r in records),
        errored=sum(r.error_type is not None for r in records),
        input_tokens=sum(r.input_tokens for r in records),
        output_tokens=sum(r.output_tokens for r in records),
        latency_mean=statistics.fmean(lat) if lat else 0.0,
        latency_p50=percentile(lat, 50),
        latency_p95=percentile(lat, 95),
    )


def split_records(
    records: list[EvalRecord], split: Split
) -> tuple[list[EvalRecord], list[EvalRecord]]:
    """Return (tuning, held_out). An unknown database raises KeyError from Split.role."""
    tuning, held_out = [], []
    for r in records:
        (tuning if split.role(r.db_id) == "tuning" else held_out).append(r)
    return tuning, held_out


def _pct(x: float) -> str:
    return f"{x:.1%}"


def _summary_row(label: str, s: GroupStats, prices: Prices | None) -> str:
    lo, hi = s.ci
    cost = s.cost(prices)
    cost_cell = f"${cost:.2f}" if cost is not None else "n/a"
    per_q = f"${cost / s.n:.4f}" if cost is not None and s.n else "n/a"
    return (
        f"| {label} | {s.n} | {_pct(s.accuracy)} ({_pct(lo)} to {_pct(hi)}) | "
        f"{s.errored} | {s.latency_mean:.1f} / {s.latency_p50:.1f} / {s.latency_p95:.1f} | "
        f"{s.input_tokens:,} / {s.output_tokens:,} | {cost_cell} ({per_q} per question) |"
    )


def _breakdown(title: str, key: str, records: list[EvalRecord], order: list[str] | None = None):
    groups: dict[str, list[EvalRecord]] = {}
    for r in records:
        groups.setdefault(getattr(r, key), []).append(r)
    names = order or sorted(groups)
    lines = [f"| {title} | n | accuracy (95% CI) |", "|---|---|---|"]
    for name in names:
        if name not in groups:
            continue
        s = group_stats(groups[name])
        lo, hi = s.ci
        lines.append(f"| {name} | {s.n} | {_pct(s.accuracy)} ({_pct(lo)} to {_pct(hi)}) |")
    return lines


def build_report(
    records: list[EvalRecord],
    split: Split,
    *,
    condition: str,
    prices: Prices | None = None,
    excluded: int = 0,
) -> str:
    """Render the markdown report for one condition."""
    tuning, held_out = split_records(records, split)
    models = sorted({r.model for r in records if r.model})
    prompts = sorted({r.prompt_version for r in records if r.prompt_version})
    levels = ["simple", "moderate", "challenging"]

    out = [
        f"# Report: {condition}",
        "",
        f"- Model: {', '.join(models) or 'none'}",
        f"- Prompt version: {', '.join(prompts) or 'none'}",
        f"- Questions scored: {len(records)} (excluded for unstable gold: {excluded})",
        "- Accuracy is execution accuracy with a 95% Wilson interval.",
        "- Latency is seconds per question: mean / p50 / p95 (model call plus SQL run).",
        "- Tokens are input / output totals.",
        "- Cost uses the prices given at report time: "
        + (
            f"${prices.input_per_m}/M input, ${prices.output_per_m}/M output."
            if prices
            else "none given, so cost is n/a."
        ),
        "",
        "## Summary",
        "",
        "| split | n | accuracy (95% CI) | SQL errors | latency (s) | tokens | cost |",
        "|---|---|---|---|---|---|---|",
        _summary_row("tuning", group_stats(tuning), prices),
        _summary_row("held-out", group_stats(held_out), prices),
        _summary_row("all", group_stats(records), prices),
        "",
        "## Tuning: by difficulty",
        "",
        *_breakdown("difficulty", "difficulty", tuning, levels),
        "",
        "## Tuning: by database",
        "",
        *_breakdown("database", "db_id", tuning),
        "",
        "## Held-out: by difficulty",
        "",
        *_breakdown("difficulty", "difficulty", held_out, levels),
        "",
        "Held-out failures are not listed. They stay unread until the final run (T19).",
        "",
    ]
    return "\n".join(out)
