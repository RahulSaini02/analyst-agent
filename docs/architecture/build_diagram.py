# ruff: noqa: E501  (the page is an HTML and CSS template; its lines stay as written)
"""Build the architecture diagram: docs/architecture/index.html (page) and a poster for the PNG.

Usage:
  1. Download the Simple Icons SVGs (CC0) listed in SLUGS into a folder, from
     https://cdn.jsdelivr.net/npm/simple-icons@16.41.0/icons/<slug>.svg
  2. python -I docs/architecture/build_diagram.py <icons folder> docs/architecture/index.html \
       <poster.html>
  3. Render the PNG from the poster with headless Chrome:
     chrome --headless=new --hide-scrollbars --force-device-scale-factor=2 \
       --window-size=1600,1050 --virtual-time-budget=8000 \
       --screenshot=docs/architecture/architecture.png file://<poster.html>

Only each icon's path data is used, and it is checked to be path data before it is inlined.
"""

import html
import re
import sys
from pathlib import Path

ICON_DIR = Path(sys.argv[1])
PAGE = Path(sys.argv[2])
POSTER = Path(sys.argv[3])
W, H = 1600, 1050
PATH_OK = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9 .,\-eE]+$")


def icon_path(slug):
  text = (ICON_DIR / f"{slug}.svg").read_text()
  d = re.search(r'<path d="([^"]+)"', text).group(1)
  assert PATH_OK.match(d), slug  # path data only, nothing else gets in
  return d


SLUGS = """python postgresql claude anthropic langgraph fastapi streamlit docker githubactions
opentelemetry pydantic uv ruff pytest sqlite clickhouse redis minio""".split()
ICONS = {s: icon_path(s) for s in SLUGS}

# Hand-drawn glyphs (24x24, stroked) for things without a logo.
GLYPHS = {
  "shield": '<path d="M12 2.5 19.5 5.5V11c0 5-3.3 8.8-7.5 10.5C7.8 19.8 4.5 16 4.5 11V5.5Z"/>',
  "vote": "".join(f'<circle cx="{x}" cy="12" r="2.6"/>' for x in (3, 7.5, 12, 16.5, 21)),
  "fork": '<path d="M12 22V12M12 12 4.5 3M12 12l7.5-9"/>',
  "doc": '<path d="M6 2.5h8.5L19 7v14.5H6Z M14.5 2.5V7H19 M9 11h7M9 14.5h7M9 18h5"/>',
  "langfuse": '<path d="M2 9c5-5 9-5 12 0s6 5 9 0M2 15c5 5 9 5 12 0s6-5 9 0"/>'
  '<ellipse cx="9.5" cy="12" rx="6" ry="7.5"/>',
}


def esc(s):
  return html.escape(s, quote=True)


def icon(name, x, y, size=20, cls="ic"):
  if name in ICONS:
    return (
      f'<svg class="{cls}" x="{x}" y="{y}" width="{size}" height="{size}" viewBox="0 0 24 24">'
      f'<path d="{ICONS[name]}"/></svg>'
    )
  return (
    f'<svg class="{cls} gl" x="{x}" y="{y}" width="{size}" height="{size}" viewBox="0 0 24 24">'
    f"{GLYPHS[name]}</svg>"
  )


def box(x, y, w, h, icons, title, lines, red=False, guard=False):
  out = [
    f'<rect class="bx{" red" if red else ""}" x="{x}" y="{y}" width="{w}" height="{h}" rx="3"/>'
  ]
  for i, name in enumerate(icons):
    out.append(
      icon(name, x + 10 + i * 26, y + 10, 20, "ic red" if red and name in GLYPHS else "ic")
    )
  if guard:
    out.append(icon("shield", x + w - 26, y + 10, 16, "ic"))
  out.append(f'<text class="t" x="{x + 10}" y="{y + 50}">{esc(title)}</text>')
  for i, line in enumerate(lines):
    out.append(f'<text class="s" x="{x + 10}" y="{y + 68 + i * 17}">{esc(line)}</text>')
  return "".join(out)


def arrow(points, label=None, at=None, red=False, dash=False, anchor="middle"):
  cls = "ar" + (" red" if red else "") + (" dash" if dash else "")
  pts = " ".join(f"{x},{y}" for x, y in points)
  marker = "url(#hr)" if red else "url(#hk)"
  out = [f'<polyline class="{cls}" points="{pts}" marker-end="{marker}"/>']
  if label:
    lx, ly = at
    out.append(
      f'<text class="lab{" red" if red else ""}" x="{lx}" y="{ly}" text-anchor="{anchor}">'
      f"{esc(label)}</text>"
    )
  return "".join(out)


def lane_label(x, y, title, note):
  return (
    f'<text class="ln" x="{x}" y="{y}">{esc(title)}</text>'
    f'<text class="s" x="{x}" y="{y + 19}">{esc(note)}</text>'
  )


def figure(with_header):
  p = []
  if with_header:
    p.append(f'<rect class="ink" x="0" y="0" width="{W}" height="8"/>')
    p.append('<text class="h1" x="32" y="64">Data analyst agent</text>')
    p.append(
      '<text class="sub" x="32" y="94">Onboards an unfamiliar Postgres database, answers in '
      "checked SQL, and flags itself when unsure.</text>"
    )
    p.append(
      f'<text class="s" x="{W - 32}" y="64" text-anchor="end">Architecture, December 2026</text>'
    )
  for y in (112, 308, 712, 904):
    p.append(f'<line class="rule" x1="32" y1="{y}" x2="1250" y2="{y}"/>')

  # Lane 1: onboard, once per database.
  p.append(lane_label(32, 140, "Onboard", "once per database; a person approves the result"))
  l1 = [
    (32, ["postgresql"], "BIRD databases", ["Postgres 16, 11 schemas", "loaded once"]),
    (285, ["python"], "Profile columns", ["types, nulls, top values", "dirty-value flags"]),
    (538, ["claude"], "Draft the layer", ["Claude writes YAML", "a confidence per entry"]),
    (791, ["streamlit"], "Human review", ["accept, edit or reject", "hash-chained audit log"]),
    (1044, ["doc"], "Semantic layer", ["reviewed YAML in git", "plus sensitivity tags"]),
  ]
  for x, ics, t, ls in l1:
    p.append(box(x, 172, 190, 96, ics, t, ls))
  for (x, _, _, _), lab in zip(l1[:-1], ["read-only", "profile", "draft", "approve"], strict=True):
    p.append(arrow([(x + 192, 220), (x + 249, 220)], lab, (x + 221, 212)))

  # Lane 2: answer, per question.
  p.append(lane_label(440, 350, "Answer", "per question"))
  p.append(box(32, 336, 150, 76, ["streamlit", "fastapi"], "Ask", ["chat UI or REST"]))
  p.append(box(32, 466, 150, 100, ["shield"], "Request policy", ["refuses writes", "and secrets"]))
  p.append(arrow([(107, 414), (107, 462)], "question", (115, 444), anchor="start"))
  # The graph.
  p.append('<rect class="cont" x="222" y="430" width="1010" height="150" rx="4"/>')
  p.append(icon("langgraph", 270, 437, 16))
  p.append('<text class="lab" x="292" y="450">LangGraph state graph, one run per question</text>')
  nodes = [
    (242, ["claude"], "Write 5 SQL", ["Opus 5.5, parallel", "cached prefix"], False, False),
    (447, ["shield"], "AST guard", ["sqlglot: 1 SELECT", "no catalogs"], False, False),
    (652, ["postgresql"], "Run read-only", ["analyst_ro role", "60 s, 10k rows"], False, True),
    (857, ["vote"], "Vote", ["compare results", "agreement k of 5"], True, False),
    (1062, ["fork"], "Gate", ["5 of 5: answer", "else: flag it"], True, False),
  ]
  for x, ics, t, ls, red, guard in nodes:
    p.append(box(x, 466, 150, 100, ics, t, ls, red=red, guard=guard))
  p.append(arrow([(184, 516), (238, 516)], "allowed", (211, 508)))
  for (x, *_), lab, red in zip(
    nodes[:-1], ["5 SQL", "passed", "rows", "k of 5"], [False, False, False, True], strict=True
  ):
    p.append(arrow([(x + 152, 516), (x + 201, 516)], lab, (x + 177, 508), red=red))
  # Semantic layer feeds the writer's cached prefix.
  p.append(
    arrow([(1139, 270), (1139, 292), (256, 292), (256, 462)], "cached prompt prefix", (700, 286))
  )
  # Unsure: ask; otherwise answer or flag.
  p.append(box(1062, 336, 150, 76, ["claude"], "Ask to clarify", ["answers are saved"]))
  p.append(arrow([(1137, 466), (1137, 416)], "unsure", (1145, 426), red=True, anchor="start"))
  row_c = [
    (1062, ["shield"], "Mask PII", ["sensitivity tags", "and name rules"]),
    (832, ["claude"], "Narrate", ["Haiku 5.5", "numbers checked"]),
    (602, ["streamlit"], "Answer", ["text, SQL, rows", "confidence, flag"]),
    (372, ["sqlite"], "Usage log", ["cost, feedback", "admin dashboard"]),
  ]
  for i, (x, ics, t, ls) in enumerate(row_c):
    p.append(box(x, 606, 150, 100, ics, t, ls, guard=i == 1))  # Mask's icon is the shield
  p.append(
    arrow([(1137, 568), (1137, 602)], "answer or flag", (1145, 597), red=True, anchor="start")
  )
  for (x, *_), lab in zip(row_c[:-1], ["masked", "checked", "logged"], strict=True):
    p.append(arrow([(x - 2, 656), (x - 76, 656)], lab, (x - 39, 648)))
  # Traces from every step.
  p.append(
    arrow([(107, 568), (107, 774)], "spans from every step", (115, 690), dash=True, anchor="start")
  )

  # Lane 3: measure.
  p.append(lane_label(232, 742, "Measure", "every run traced, every change gated"))
  p.append(
    box(
      32,
      778,
      300,
      112,
      ["langfuse", "opentelemetry"],
      "Langfuse traces",
      ["one trace per question", "a generation per model call", "tools, guardrails, feedback"],
    )
  )
  for i, s in enumerate(["clickhouse", "redis", "minio", "postgresql"]):
    p.append(icon(s, 232 + i * 22, 790, 16, "ic dim"))
  p.append(
    box(
      372,
      778,
      290,
      112,
      ["python", "pytest"],
      "Eval harness",
      [
        "BIRD Mini-Dev: 500 questions",
        "8 databases tune, 3 sealed",
        "bootstrap intervals, paired tests",
      ],
    )
  )
  p.append(
    box(
      712,
      778,
      260,
      112,
      ["githubactions"],
      "CI gate",
      [
        "ruff, pytest, 30 attack cases",
        "50-question eval, cached replies",
        "fails when accuracy drops",
      ],
    )
  )
  p.append(
    box(
      1022,
      778,
      220,
      112,
      ["doc"],
      "Frozen config",
      ["prompt hashes", "threshold, layer process", "locked before held-out"],
    )
  )
  p.append(arrow([(664, 834), (708, 834)], "subset", (686, 826)))
  p.append(arrow([(974, 834), (1018, 834)], "checks", (996, 826)))

  # Results column.
  rx = 1290
  p.append(f'<rect class="ink" x="{rx}" y="112" width="{W - 32 - rx}" height="4"/>')
  p.append(f'<text class="ln" x="{rx}" y="146">Results, tuning split</text>')
  p.append(f'<text class="s" x="{rx}" y="165">BIRD Mini-Dev, 367 questions</text>')
  figs = [
    ("80.1%", "strict execution accuracy", "95% interval 76.0 to 84.2", False),
    ("15.5%", "silent wrong: answered, wrong and", "not flagged; flags caught another 4.4%", True),
    ("+21.5", "points, Opus over Sonnet", "same 5-candidate agent, p < 0.001", False),
    ("$0.03", "per question, approximately", "schema prefix cached across calls", False),
  ]
  for i, (big, l1_, l2, red) in enumerate(figs):
    y = 236 + i * 150
    p.append(f'<text class="big{" red" if red else ""}" x="{rx - 3}" y="{y}">{esc(big)}</text>')
    p.append(f'<text class="t2" x="{rx}" y="{y + 28}">{esc(l1_)}</text>')
    p.append(f'<text class="s" x="{rx}" y="{y + 47}">{esc(l2)}</text>')
  for i, line in enumerate(["3 held-out databases stay sealed", "until the final run."]):
    p.append(f'<text class="s" x="{rx}" y="{838 + i * 18}">{esc(line)}</text>')

  # Principles band.
  p.append(f'<rect class="ink" x="32" y="912" width="{W - 64}" height="3"/>')
  p.append('<text class="ln" x="32" y="946">Design principles</text>')
  principles = [
    ("Safety in code, not prompts:", "5 guards, from policy to masking", False),
    ("Uncertainty is an output:", "the vote sets the confidence", True),
    ("Pure nodes, injected client:", "evals replay offline", False),
    ("A person approves", "the semantic layer", False),
    ("One trace per question,", "one generation per model call", False),
    ("Measured honestly: holdout,", "intervals and a CI gate", False),
  ]
  for i, (a, b, red) in enumerate(principles):
    x = 292 + i * 213
    p.append(f'<text class="t2{" red" if red else ""}" x="{x}" y="946">{esc(a)}</text>')
    p.append(f'<text class="s" x="{x + (18 if i == 0 else 0)}" y="965">{esc(b)}</text>')
  p.append(icon("shield", 292, 953, 14, "ic"))  # the mark on the five guard boxes

  # Stack band.
  p.append('<text class="ln" x="32" y="1022">Stack</text>')
  stack = [
    ("python", "Python 3.12"),
    ("uv", "uv"),
    ("ruff", "ruff"),
    ("pytest", "pytest"),
    ("pydantic", "Pydantic"),
    ("anthropic", "Anthropic SDK"),
    (None, "sqlglot"),
    (None, "psycopg 3"),
    ("docker", "Docker"),
    ("githubactions", "GitHub Actions"),
    ("opentelemetry", "OpenTelemetry"),
  ]
  x = 292
  for slug, name in stack:
    if slug:
      p.append(icon(slug, x, 1007, 18))
      x += 24
    p.append(f'<text class="s" x="{x}" y="1022">{esc(name)}</text>')
    x += int(len(name) * 7.2) + 26
  return p


DEFS = (
  '<defs><marker id="hk" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
  'orient="auto-start-reverse"><path class="mk" d="M0 0 10 5 0 10Z"/></marker>'
  '<marker id="hr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
  'orient="auto-start-reverse"><path class="mk red" d="M0 0 10 5 0 10Z"/></marker></defs>'
)
CLAIM = (
  "Architecture of the data analyst agent: a reviewed semantic layer feeds a LangGraph run that "
  "writes five SQL candidates with Claude, guards and runs them read-only, votes on the results "
  "and answers only at five of five agreement, flagging or asking otherwise; Langfuse traces "
  "every step and a CI gate measures every change."
)


def svg(with_header):
  y0 = 0 if with_header else 104
  h = H - y0
  return (
    f'<svg class="dia" viewBox="0 {y0} {W} {h}" role="img" aria-label="{esc(CLAIM)}" '
    f'xmlns="http://www.w3.org/2000/svg">{DEFS}{"".join(figure(with_header))}</svg>'
  )


CSS = """
:root{color-scheme:light dark;--bg:light-dark(#fff,#0e0e0e);--ink:light-dark(#0b0b0b,#f1f1f1);
--grey:light-dark(#666,#a3a3a3);--line:light-dark(#d9d9d9,#2e2e2e);--panel:light-dark(#fff,#151515);
--red:light-dark(#e4002b,#ff4d63)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Archivo,system-ui,sans-serif;overflow-x:clip}
.dia{display:block;width:100%;height:auto;font-family:Archivo,system-ui,sans-serif}
.dia .bx{fill:var(--panel);stroke:var(--ink);stroke-width:1.4}
.dia .bx.red{stroke:var(--red);stroke-width:2.6}
.dia .cont{fill:none;stroke:var(--grey);stroke-width:1.3;stroke-dasharray:7 5}
.dia .ar{fill:none;stroke:var(--ink);stroke-width:1.6}
.dia .ar.red{stroke:var(--red);stroke-width:2.2}
.dia .ar.dash{stroke-dasharray:5 4;stroke:var(--grey)}
.dia .mk{fill:var(--ink)}.dia .mk.red{fill:var(--red)}
.dia .ic{color:var(--ink);fill:currentColor}.dia .ic.dim{color:var(--grey)}
.dia .ic.red{color:var(--red)}
.dia .gl{fill:none;stroke:currentColor;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.dia .gl circle{fill:currentColor;stroke:none}
.dia .ink{fill:var(--ink)}
.dia .rule{stroke:var(--line);stroke-width:1}
.dia text{fill:var(--ink)}
.dia .h1{font-size:44px;font-weight:800;font-stretch:112%}
.dia .sub{font-size:17px;fill:var(--grey)}
.dia .ln{font-size:18px;font-weight:800;font-stretch:112%}
.dia .t{font-size:15px;font-weight:700}
.dia .t2{font-size:14px;font-weight:700}
.dia .s{font-size:13px;fill:var(--grey)}
.dia .lab{font-size:12px;font-weight:600}
.dia text.big{font-size:56px;font-weight:800;font-stretch:112%}
.dia text.big.red,.dia text.t2.red,.dia text.lab.red{fill:var(--red)}
"""
FONTS = (
  '<link rel="preconnect" href="https://fonts.googleapis.com">'
  '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
  '<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,400..800'
  '&display=swap" rel="stylesheet">'
)

PRINCIPLES = [
  (
    "Safety lives in code, not in prompts",
    "The request policy refuses data changes and requests for secrets before any model call. "
    "sqlglot parses every query and allows one SELECT, with no system catalogs or risky functions. "
    "The analyst_ro role can only read, inside read-only transactions with a timeout and a row cap. "
    "Sensitive columns are masked before anyone, the narrator included, sees them, and the "
    "narrator cannot cite a number that is not in the result.",
  ),
  (
    "Uncertainty is an output",
    "Claude writes five SQL candidates in parallel. Each distinct query runs once and the results "
    "are compared as sets. Agreement is the confidence: only five of five answers unflagged; "
    "anything less comes back flagged, with an optional clarifying question whose answer is saved "
    "and reused.",
  ),
  (
    "Pure nodes, an injected model client",
    "Every graph node is a function of its inputs plus a model client passed in. Evals swap in "
    "recorded replies, so a pull request's eval gate replays from a response cache instead of "
    "paying for the model again.",
  ),
  (
    "A person approves the semantic layer",
    "Profiling is automatic and Claude drafts the YAML with a confidence per entry, but a person "
    "accepts, edits or rejects every entry, and each decision lands in a hash-chained audit log.",
  ),
  (
    "One trace per question",
    "Langfuse groups each chat session's questions. Inside a trace: the agent run, a generation per "
    "model call with its prompt, thinking, tokens and cost, every SQL query as a tool, the "
    "guardrails as their own steps, and thumbs up or down as a score.",
  ),
  (
    "Measured honestly",
    "Tuned on 8 databases with 3 held out and sealed. Every number carries a bootstrap interval, "
    "paired tests decide comparisons, prompts and thresholds are frozen by hash before the "
    "held-out run, and CI fails a change that drops accuracy.",
  ),
]


def page():
  cards = "".join(f"<article><h3>{esc(t)}</h3><p>{esc(b)}</p></article>" for t, b in PRINCIPLES)
  return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Analyst agent architecture</title>
<meta name="claude:search" content="An architecture diagram of a data analyst agent that answers questions about a Postgres database in SQL. It shows onboarding with a reviewed semantic layer, a LangGraph run that writes five SQL candidates with Claude and votes on their results, safety guards, Langfuse tracing and an evaluation gate, with tech stack logos and design principles. A systems design poster in black, white and red.">
{FONTS}
<style>{CSS}
.band{{padding-block:clamp(24px,4vw,56px);padding-inline:max(5vw,16px)}}
header.band{{border-top:8px solid var(--ink);padding-bottom:12px}}
h1{{font-size:clamp(32px,5vw,52px);line-height:1.05;font-weight:800;font-stretch:112%;margin:0 0 10px}}
header p{{margin:0;max-width:70ch;color:var(--grey);font-size:17px}}
figure{{margin:0}}.wrap{{overflow-x:auto}}.wrap svg{{min-width:900px}}
figcaption{{color:var(--grey);font-size:14px;max-width:90ch;margin-top:10px}}
h2{{font-size:28px;line-height:1.1;font-weight:800;font-stretch:112%;margin:0 0 20px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:28px 40px;border-top:3px solid var(--ink);padding-top:24px}}
article h3{{font-size:17px;margin:0 0 6px}}article p{{margin:0;max-width:62ch}}
article:nth-child(2) h3{{color:var(--red)}}
footer{{color:var(--grey);font-size:13px}}
</style></head><body>
<header class="band"><h1>Analyst agent architecture</h1>
<p>Onboards an unfamiliar Postgres database, answers in checked SQL, and flags itself when unsure.</p></header>
<section class="band"><figure><div class="wrap">{svg(False)}</div>
<figcaption>Red marks the confidence path: five candidates vote, and only unanimous answers go out unflagged. Shields mark the five guards enforced in code. Results are from the tuning split; the held-out databases are still sealed.</figcaption></figure></section>
<section class="band"><h2>The design principles behind it</h2><div class="grid">{cards}</div></section>
<footer class="band">Logos from Simple Icons 16.41.0 (CC0); trademarks belong to their owners. The Langfuse mark is redrawn in one colour. Numbers from the BIRD Mini-Dev tuning split, December 2026.</footer>
</body></html>
"""


def poster():
  return f"""<!DOCTYPE html>
<html lang="en" data-theme="light"><head><meta charset="utf-8"><title>poster</title>{FONTS}
<style>{CSS}body{{width:{W}px;background:#fff}}</style></head><body>{svg(True)}</body></html>
"""


PAGE.parent.mkdir(parents=True, exist_ok=True)
PAGE.write_text(page())
POSTER.write_text(poster())
print("wrote", PAGE, POSTER, "| page bytes", len(page()))
