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
    # Needed only for runs that used the prompt cache. Never derived from input_per_m.
    cache_write_per_m: float | None = None
    cache_read_per_m: float | None = None


@dataclass(frozen=True)
class GroupStats:
    n: int
    matched: int
    errored: int  # predicted SQL failed to run
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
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
        """Dollar cost. input_tokens is the total, so the cached parts are priced separately."""
        if prices is None:
            return None
        cached = self.cache_read_tokens + self.cache_write_tokens
        if cached and (prices.cache_write_per_m is None or prices.cache_read_per_m is None):
            return None  # cache prices were not given, and are never guessed
        uncached = self.input_tokens - cached
        total = uncached * prices.input_per_m + self.output_tokens * prices.output_per_m
        if cached:
            total += self.cache_write_tokens * prices.cache_write_per_m
            total += self.cache_read_tokens * prices.cache_read_per_m
        return total / 1_000_000


def group_stats(records: list[EvalRecord]) -> GroupStats:
    lat = [r.latency_s for r in records]
    return GroupStats(
        n=len(records),
        matched=sum(r.match for r in records),
        errored=sum(r.error_type is not None for r in records),
        input_tokens=sum(r.input_tokens for r in records),
        output_tokens=sum(r.output_tokens for r in records),
        cache_read_tokens=sum(r.cache_read_tokens for r in records),
        cache_write_tokens=sum(r.cache_write_tokens for r in records),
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


# ---------------------------------------------------------------------------
# Paired comparison of two conditions (T5.3)
# ---------------------------------------------------------------------------


def mcnemar_exact_p(only_a: int, only_b: int) -> float:
    """Two-sided exact McNemar p-value from the discordant counts. 1.0 when both are zero."""
    n = only_a + only_b
    if n == 0:
        return 1.0
    k = min(only_a, only_b)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


@dataclass(frozen=True)
class PairedStats:
    n: int
    both: int
    only_a: int
    only_b: int
    neither: int

    @property
    def acc_a(self) -> float:
        return (self.both + self.only_a) / self.n if self.n else 0.0

    @property
    def acc_b(self) -> float:
        return (self.both + self.only_b) / self.n if self.n else 0.0

    @property
    def diff(self) -> float:
        return self.acc_b - self.acc_a

    @property
    def diff_ci(self) -> tuple[float, float]:
        """Approximate 95% interval for B minus A, using the paired (discordant) variance."""
        if not self.n:
            return (0.0, 0.0)
        d = self.only_b - self.only_a
        var = max(0.0, (self.only_a + self.only_b) - d**2 / self.n)
        half = Z95 * math.sqrt(var) / self.n
        return (self.diff - half, self.diff + half)

    @property
    def p_value(self) -> float:
        return mcnemar_exact_p(self.only_a, self.only_b)


def paired_stats(a: list[EvalRecord], b: list[EvalRecord]) -> PairedStats:
    """Pair records by question id. Questions missing from either side are ignored."""
    b_by_id = {r.question_id: r for r in b}
    both = only_a = only_b = neither = 0
    for ra in a:
        rb = b_by_id.get(ra.question_id)
        if rb is None:
            continue
        if ra.match and rb.match:
            both += 1
        elif ra.match:
            only_a += 1
        elif rb.match:
            only_b += 1
        else:
            neither += 1
    return PairedStats(both + only_a + only_b + neither, both, only_a, only_b, neither)


def _pval(p: float) -> str:
    return "<0.001" if p < 0.001 else f"{p:.3f}"


def _pp(x: float) -> str:
    return f"{x * 100:+.1f}"


def _paired_row(label: str, p: PairedStats) -> str:
    lo, hi = p.diff_ci
    return (
        f"| {label} | {p.n} | {_pct(p.acc_a)} | {_pct(p.acc_b)} | "
        f"{_pp(p.diff)} ({_pp(lo)} to {_pp(hi)}) | {p.only_b} / {p.only_a} | {_pval(p.p_value)} |"
    )


def build_comparison(
    a_records: list[EvalRecord],
    b_records: list[EvalRecord],
    split: Split,
    *,
    a_name: str,
    b_name: str,
    prices: Prices | None = None,
) -> str:
    """Render a paired A-versus-B report. Held-out rows are aggregates only."""
    a_tune, a_held = split_records(a_records, split)
    b_tune, b_held = split_records(b_records, split)
    levels = ["simple", "moderate", "challenging"]
    header = (
        f"| group | n | {a_name} | {b_name} | B minus A, points (95% CI) "
        "| only B right / only A right | McNemar p |"
    )
    sep = "|---|---|---|---|---|---|---|"

    def by_level(a_part: list[EvalRecord], b_part: list[EvalRecord]) -> list[str]:
        rows = []
        for lv in levels:
            pa = [r for r in a_part if r.difficulty == lv]
            pb = [r for r in b_part if r.difficulty == lv]
            rows.append(_paired_row(lv, paired_stats(pa, pb)))
        return rows

    def models_of(records: list[EvalRecord]) -> str:
        return ", ".join(sorted({r.model for r in records if r.model})) or "none"

    def prompts_of(records: list[EvalRecord]) -> str:
        return ", ".join(sorted({r.prompt_version for r in records if r.prompt_version})) or "none"

    cost_lines = []
    for name, recs in ((a_name, a_records), (b_name, b_records)):
        s = group_stats(recs)
        cost = s.cost(prices)
        cost_lines.append(
            f"| {name} | {s.input_tokens:,} / {s.output_tokens:,} | "
            f"{f'${cost:.2f}' if cost is not None else 'n/a'} | "
            f"{s.latency_mean:.1f} / {s.latency_p50:.1f} / {s.latency_p95:.1f} |"
        )

    out = [
        f"# Comparison: {a_name} vs {b_name}",
        "",
        f"- {a_name}: model {models_of(a_records)}, prompt {prompts_of(a_records)}",
        f"- {b_name}: model {models_of(b_records)}, prompt {prompts_of(b_records)}",
        "- Questions are paired by id; only questions scored in both runs are counted.",
        "- The interval is an approximate 95% interval for the paired difference.",
        "- McNemar p is the exact two-sided test on the questions where the runs disagree.",
        "",
        "## Summary",
        "",
        header,
        sep,
        _paired_row("tuning", paired_stats(a_tune, b_tune)),
        _paired_row("held-out", paired_stats(a_held, b_held)),
        _paired_row("all", paired_stats(a_records, b_records)),
        "",
        "## Tuning: by difficulty",
        "",
        header,
        sep,
        *by_level(a_tune, b_tune),
        "",
        "## Held-out: by difficulty",
        "",
        header,
        sep,
        *by_level(a_held, b_held),
        "",
        "## Cost and latency",
        "",
        "| condition | tokens (in / out) | cost | latency s (mean / p50 / p95) |",
        "|---|---|---|---|",
        *cost_lines,
        "",
        "Held-out failures are not listed. They stay unread until the final run (T19).",
        "",
    ]
    return "\n".join(out)
