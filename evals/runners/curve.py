"""Silent-wrong rate and the coverage-accuracy curve (T13.6, T13.7).

Silent wrong: the agent returned an answer with no uncertainty flag, and the answer was wrong.
Every single-call condition returns every answer unflagged, so for them it is simply the miss
rate. For an agent run an answer is silent only when its outcome is "answered": a low_confidence
answer, an abstention, a question to the user and a failed query are all visible to the user.

Coverage-accuracy curve: sort the answers by confidence and sweep a threshold. Coverage is the
share of all questions answered at or above it, accuracy the share of those answers that are right.
A good confidence score lets coverage fall while accuracy rises.
"""

from __future__ import annotations

from dataclasses import dataclass

from evals.runners.records import EvalRecord
from evals.runners.report import wilson_interval

SILENT_OUTCOMES = ("", "answered")  # "" is a single-call run, which always answers unflagged


@dataclass(frozen=True)
class SilentWrong:
  n: int
  silent_wrong: int
  answered_unflagged: int

  @property
  def rate(self) -> float:
    return self.silent_wrong / self.n if self.n else 0.0

  @property
  def ci(self) -> tuple[float, float]:
    return wilson_interval(self.silent_wrong, self.n)

  @property
  def of_answers(self) -> float:
    """Share of unflagged answers that are wrong."""
    return self.silent_wrong / self.answered_unflagged if self.answered_unflagged else 0.0


def silent_wrong(records: list[EvalRecord]) -> SilentWrong:
  unflagged = [r for r in records if r.outcome in SILENT_OUTCOMES]
  wrong = [r for r in unflagged if not r.match]
  return SilentWrong(len(records), len(wrong), len(unflagged))


@dataclass(frozen=True)
class CurvePoint:
  threshold: float  # answer when confidence is at least this
  answered: int
  correct: int
  n: int

  @property
  def coverage(self) -> float:
    return self.answered / self.n if self.n else 0.0

  @property
  def accuracy(self) -> float:
    return self.correct / self.answered if self.answered else 0.0

  @property
  def correct_of_all(self) -> float:
    return self.correct / self.n if self.n else 0.0


def coverage_curve(records: list[EvalRecord]) -> list[CurvePoint]:
  """One point per distinct confidence, from the strictest threshold to answering everything.

  A record with no confidence (a run that failed, abstained or never reached the critic) counts
  as never answered at any threshold above zero, and is answered only at threshold 0.
  """
  n = len(records)
  scored = [r for r in records if r.confidence is not None]
  levels = sorted({r.confidence for r in scored}, reverse=True)
  points = []
  for level in levels:
    answered = [r for r in scored if r.confidence >= level]
    points.append(CurvePoint(level, len(answered), sum(r.match for r in answered), n))
  return points


def accuracy_at_coverage(points: list[CurvePoint], coverage: float) -> CurvePoint | None:
  """The point with the highest coverage that is still at or below the requested coverage."""
  eligible = [p for p in points if p.coverage <= coverage]
  return max(eligible, key=lambda p: p.coverage) if eligible else None


def render_curve_svg(
  curves: dict[str, list[CurvePoint]],
  singles: dict[str, tuple[float, float]] | None = None,
  width: int = 640,
  height: int = 420,
) -> str:
  """A small SVG line chart: coverage on x, accuracy among answered on y, both 0 to 1."""
  left, right, top, bottom = 56, 150, 24, 48
  pw, ph = width - left - right, height - top - bottom

  def x(value: float) -> float:
    return left + value * pw

  def y(value: float) -> float:
    return top + (1 - value) * ph

  palette = ["#2a6fdb", "#d9822b", "#2e9e6b", "#a24bd4", "#c8374f", "#6b7280"]
  parts = [
    f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
    'font-family="sans-serif" font-size="11">',
    '<rect width="100%" height="100%" fill="white"/>',
  ]
  for step in range(0, 11, 2):
    v = step / 10
    parts.append(f'<line x1="{x(0)}" y1="{y(v)}" x2="{x(1)}" y2="{y(v)}" stroke="#e5e7eb"/>')
    parts.append(f'<line x1="{x(v)}" y1="{y(0)}" x2="{x(v)}" y2="{y(1)}" stroke="#e5e7eb"/>')
    parts.append(f'<text x="{x(0) - 6}" y="{y(v) + 4}" text-anchor="end">{v:.1f}</text>')
    parts.append(f'<text x="{x(v)}" y="{y(0) + 16}" text-anchor="middle">{v:.1f}</text>')
  parts.append(f'<text x="{x(0.5)}" y="{height - 8}" text-anchor="middle">coverage</text>')
  parts.append(
    f'<text x="14" y="{y(0.5)}" text-anchor="middle" transform="rotate(-90 14 {y(0.5)})">'
    "accuracy of answers</text>"
  )

  def legend(row: int, color: str, label: str) -> None:
    lx, ly = width - right + 12, top + 8 + row * 18
    parts.append(f'<rect x="{lx}" y="{ly}" width="10" height="10" fill="{color}"/>')
    parts.append(f'<text x="{lx + 16}" y="{ly + 9}">{label}</text>')

  for index, (name, points) in enumerate(curves.items()):
    color = palette[index % len(palette)]
    ordered = sorted(points, key=lambda p: p.coverage)
    path = " ".join(f"{x(p.coverage):.1f},{y(p.accuracy):.1f}" for p in ordered)
    if path:
      parts.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2"/>')
    legend(index, color, name)
  offset = len(curves)
  for index, (name, (cov, acc)) in enumerate((singles or {}).items()):
    color = palette[(offset + index) % len(palette)]
    parts.append(f'<circle cx="{x(cov):.1f}" cy="{y(acc):.1f}" r="5" fill="{color}"/>')
    legend(offset + index, color, name)
  parts.append("</svg>")
  return "\n".join(parts)
