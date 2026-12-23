"""Admin dashboard: agent usage, evaluation results and the log of every question.

Usage comes from the app's usage log (one row per agent run). Evaluation numbers come from the
records files in evals/reports, tuning questions only: the held-out databases stay sealed until
the final run, so this page cannot be used to tune against them.
"""

from __future__ import annotations

import os

import altair as alt
import pandas as pd
import streamlit as st

from analyst.service.analyst import DEFAULT_CONFIG, DEFAULT_MODEL
from apps.ui.common import (
  BLUE,
  INK_2,
  MUTED,
  OUTCOMES,
  fmt_cost,
  fmt_pct,
  get_store,
  pretty_db,
  style,
)
from evals.runners import dashboard

TARGET = 0.85  # accuracy target for answers returned without a flag
DEPLOYED_CONDITION = os.getenv("ANALYST_CONFIG", DEFAULT_CONFIG)
DEPLOYED_MODEL = os.getenv("ANALYST_MODEL", DEFAULT_MODEL)


def is_deployed(run) -> bool:
  return run.condition == DEPLOYED_CONDITION and run.model.startswith(DEPLOYED_MODEL)


HEADLINE = {
  "baseline_a",
  "baseline_b",
  "baseline_c",
  "baseline_c2",
  "agent_d_noplan",
  "agent_e",
  "agent_v",
  "agent_v_hint",
  "agent_f",
  "agent_f_sim",
  "agent_vu",
}
SUPERSEDED = {"baseline_a"}  # the first A prompt (v1); baseline_a_v2 replaced it

store = get_store()
st.title("Admin dashboard")
usage_tab, evals_tab, log_tab = st.tabs(["Usage", "Evaluations", "Query log"])

# ---- usage --------------------------------------------------------------------------------

with usage_tab:
  period = st.segmented_control(
    "Period", ["Last 7 days", "Last 30 days", "All time"], default="Last 30 days"
  )
  days = {"Last 7 days": 7, "Last 30 days": 30}.get(period or "All time")
  stats = store.stats(days)
  if not stats["runs"]:
    st.info("No questions yet in this period. Ask something on the Ask page.")
  else:
    runs = stats["runs"]
    cols = st.columns(6)
    cols[0].metric("Questions", f"{stats['questions']:,}", help="Excluding follow-up runs")
    cols[1].metric(
      "Answered, no flag",
      fmt_pct(stats["answered"] / runs, 0),
      help="Runs that ended with a confident answer",
    )
    cols[2].metric("Asked back", fmt_pct(stats["clarify"] / runs, 0))
    cols[3].metric(
      "Rated helpful",
      fmt_pct(stats["helpful_rate"], 0),
      help=f"{stats['thumbs_up']} up, {stats['thumbs_down']} down",
    )
    cols[4].metric(
      "Model cost",
      fmt_cost(stats["cost_usd"]),
      help=f"{fmt_cost(stats['cost_per_question'])} per question",
    )
    cols[5].metric(
      "Median time",
      f"{stats['median_latency_s']:.1f}s",
      help=f"90th percentile {stats['p90_latency_s']:.1f}s",
    )

    daily = pd.DataFrame(store.daily(days or 3650))
    if not daily.empty:
      daily["outcome"] = daily["status"].map(lambda st_: OUTCOMES.get(st_, (st_, MUTED))[0])
      present = [key for key in OUTCOMES if key in set(daily["status"])]
      # Only the outcomes present get a legend entry; each keeps its fixed color.
      domain = [OUTCOMES[key][0] for key in present]
      colors = [OUTCOMES[key][1] for key in present]
      left, right = st.columns(2)
      with left:
        st.markdown("**Runs per day by outcome (UTC days)**")
        chart = (
          alt.Chart(daily)
          .mark_bar(stroke="white", strokeWidth=2, size=28)
          .encode(
            x=alt.X("day:O", title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("sum(runs):Q", title="runs"),
            color=alt.Color(
              "outcome:N",
              scale=alt.Scale(domain=domain, range=colors),
              legend=alt.Legend(columns=3),
            ),
            order=alt.Order("outcome:N"),
            tooltip=["day:O", "outcome:N", alt.Tooltip("sum(runs):Q", title="runs")],
          )
        )
        st.altair_chart(style(chart), width="stretch")
      with right:
        st.markdown("**Model cost per day (USD, UTC days)**")
        cost = daily.groupby("day", as_index=False)["cost_usd"].sum()
        chart = (
          alt.Chart(cost)
          .mark_bar(color=BLUE, cornerRadiusEnd=4, size=28)
          .encode(
            x=alt.X("day:O", title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("cost_usd:Q", title="USD"),
            tooltip=["day:O", alt.Tooltip("cost_usd:Q", format="$.4f", title="cost")],
          )
        )
        st.altair_chart(style(chart), width="stretch")
      with st.expander("Table view"):
        st.dataframe(daily, hide_index=True, width="stretch")

    left, right = st.columns([2, 1])
    with left:
      st.markdown("**By database**")
      by_db = pd.DataFrame(store.by_database())
      if not by_db.empty:
        by_db["database"] = by_db["db_id"].map(pretty_db)
        st.dataframe(
          by_db[
            ["database", "runs", "answered", "clarify", "thumbs_up", "thumbs_down", "cost_usd"]
          ],
          hide_index=True,
          width="stretch",
          column_config={
            "cost_usd": st.column_config.NumberColumn("cost", format="$%.4f"),
            "thumbs_up": "👍",
            "thumbs_down": "👎",
          },
        )
    with right:
      st.markdown("**Clarifying questions**")
      clar = store.clarification_outcomes()
      st.metric("Asked", clar["asked"])
      st.metric("Answered by the user", clar["answered_by_user"])
      st.caption(
        f"After the answer: {clar.get('answered', 0)} confident, "
        f"{clar.get('low_confidence', 0)} still flagged."
      )

# ---- evaluations --------------------------------------------------------------------------

with evals_tab:
  st.caption(
    "BIRD Mini-Dev, tuning split only (8 databases). The 3 held-out databases stay sealed until "
    "the final run. **Accuracy** compares results strictly (row order and duplicates count); "
    "**BIRD set** is the official benchmark comparison (rows as sets). **Silent wrong** is an "
    "answer returned without a flag that is wrong. **Accuracy on answered** is the share of "
    "unflagged answers that are right."
  )
  runs = dashboard.summaries()
  if not runs:
    st.info("No eval runs found in evals/reports.")
  else:
    models = sorted({r.model for r in runs if r.model})
    left, right = st.columns([3, 1])
    chosen = left.multiselect("Models", models, default=models)
    ablations = right.toggle("Show ablations", value=False, help="Planner and loop variants")
    runs = [
      r
      for r in runs
      if r.model in chosen and r.name not in SUPERSEDED and (ablations or r.condition in HEADLINE)
    ]
    if not runs:
      st.info("No runs match the filters.")
      st.stop()
    table = pd.DataFrame(
      [
        {
          "run": r.name,
          "condition": r.label,
          "model": r.model.replace("claude-", ""),
          "n": r.n,
          "accuracy": r.accuracy * 100,
          "95% CI": f"{r.accuracy_low * 100:.1f} to {r.accuracy_high * 100:.1f}",
          "BIRD set": None if r.set_accuracy is None else r.set_accuracy * 100,
          "silent wrong": r.silent_wrong_rate * 100,
          "answered": r.coverage * 100,
          "accuracy on answered": None
          if r.answered_accuracy is None
          else r.answered_accuracy * 100,
          "adjudicated on answered*": None
          if r.adjudicated_answered_accuracy is None
          else r.adjudicated_answered_accuracy * 100,
          "cost / question": r.cost_per_question,
          "median s": r.median_latency_s,
        }
        for r in runs
      ]
    )
    numeric = [c for c in table.columns if c not in ("run", "condition", "model", "95% CI")]
    table[numeric] = table[numeric].apply(pd.to_numeric, errors="coerce")  # None shows blank
    pct = {"format": "%.1f%%"}
    st.dataframe(
      table,
      hide_index=True,
      width="stretch",
      column_config={
        "accuracy": st.column_config.NumberColumn(**pct),
        "BIRD set": st.column_config.NumberColumn(**pct),
        "silent wrong": st.column_config.NumberColumn(**pct),
        "answered": st.column_config.NumberColumn(**pct),
        "accuracy on answered": st.column_config.NumberColumn(**pct),
        "adjudicated on answered*": st.column_config.NumberColumn(
          **pct,
          help="Unverified. Set matches plus mismatches an LLM judge (Opus) ruled correct or "
          "acceptable, because BIRD's gold SQL has known errors. Not comparable to leaderboards.",
        ),
        "cost / question": st.column_config.NumberColumn(format="$%.4f"),
        "median s": st.column_config.NumberColumn(format="%.1f"),
      },
    )

    st.caption(
      "\\* Adjudicated: an LLM judge re-checks only the mismatches, because an audit of BIRD "
      "Mini-Dev found errors in 52.8% of its gold examples. It is an unverified second opinion "
      "until a person labels the calibration sample (scripts/judge_run.py --calibration)."
    )
    st.markdown("**Accuracy by run, with 95% interval**")
    plot = pd.DataFrame(
      [
        {
          "run": r.name,
          "condition": r.label,
          "accuracy": r.accuracy,
          "low": r.accuracy_low,
          "high": r.accuracy_high,
          "deployed": is_deployed(r),
        }
        for r in runs
      ]
    ).sort_values("accuracy", ascending=False)
    base = alt.Chart(plot).encode(
      y=alt.Y("run:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260, labelOverlap=False))
    )
    bars = base.mark_bar(cornerRadiusEnd=4, size=12).encode(
      x=alt.X(
        "accuracy:Q", title="accuracy", axis=alt.Axis(format="%"), scale=alt.Scale(domain=[0, 1])
      ),
      color=alt.condition("datum.deployed", alt.value(BLUE), alt.value(MUTED)),
      tooltip=[
        "run:N",
        "condition:N",
        alt.Tooltip("accuracy:Q", format=".1%"),
        alt.Tooltip("low:Q", format=".1%"),
        alt.Tooltip("high:Q", format=".1%"),
      ],
    )
    whiskers = base.mark_rule(color=INK_2).encode(x="low:Q", x2="high:Q")
    st.altair_chart(style(bars + whiskers, height=30 * len(plot) + 40), width="stretch")
    st.caption(
      f"The deployed agent ({DEPLOYED_CONDITION} on {DEPLOYED_MODEL}) is in blue; other runs are "
      "grey."
    )

    st.divider()
    names = [r.name for r in runs]
    default = next((r.name for r in runs if is_deployed(r)), names[0])
    picked = st.selectbox("Inspect one run", names, index=names.index(default))
    records = dashboard.tuning_records(dashboard.REPORTS_DIR / f"{picked}.jsonl")
    summary = next(r for r in runs if r.name == picked)
    cols = st.columns(6)
    cols[0].metric("Accuracy", fmt_pct(summary.accuracy))
    cols[1].metric("BIRD set accuracy", fmt_pct(summary.set_accuracy))
    cols[2].metric("Silent wrong", fmt_pct(summary.silent_wrong_rate))
    cols[3].metric("Answered without a flag", fmt_pct(summary.coverage))
    cols[4].metric(
      "Accuracy on answered",
      fmt_pct(summary.answered_accuracy),
      help=f"Target {TARGET:.0%}",
    )
    cols[5].metric(
      "Adjudicated on answered*",
      fmt_pct(summary.adjudicated_answered_accuracy),
      help="Unverified LLM-judge adjudication of mismatches; see the note above.",
    )

    left, right = st.columns(2)
    with left:
      points = pd.DataFrame(dashboard.curve_points(records))
      st.markdown("**Coverage and accuracy as the threshold moves**")
      if points.empty:
        st.caption("This run has no confidence scores (a single-call condition).")
      else:
        line = (
          alt.Chart(points)
          .mark_line(color=BLUE, strokeWidth=2, point=alt.OverlayMarkDef(size=60, filled=True))
          .encode(
            x=alt.X("coverage:Q", axis=alt.Axis(format="%"), title="share of questions answered"),
            y=alt.Y(
              "accuracy:Q",
              axis=alt.Axis(format="%"),
              title="accuracy of those answers",
              scale=alt.Scale(domain=[0, 1]),
            ),
            tooltip=[
              alt.Tooltip("threshold:Q", format=".2f"),
              alt.Tooltip("coverage:Q", format=".1%"),
              alt.Tooltip("accuracy:Q", format=".1%"),
              "answered:Q",
            ],
          )
        )
        target = (
          alt.Chart(pd.DataFrame({"y": [TARGET]}))
          .mark_rule(color=INK_2, strokeDash=[4, 4])
          .encode(y="y:Q")
        )
        st.altair_chart(style(line + target), width="stretch")
        st.caption(f"Dashed line: the {TARGET:.0%} target for unflagged answers.")
    with right:
      st.markdown("**Accuracy by database**")
      per_db = pd.DataFrame(dashboard.breakdown(records, "db_id"))
      per_db["database"] = per_db["db_id"].map(pretty_db)
      chart = (
        alt.Chart(per_db)
        .mark_bar(color=BLUE, cornerRadiusEnd=4, size=12)
        .encode(
          x=alt.X("accuracy:Q", axis=alt.Axis(format="%"), scale=alt.Scale(domain=[0, 1])),
          y=alt.Y("database:N", sort="-x", title=None, axis=alt.Axis(labelLimit=320)),
          tooltip=["database:N", "n:Q", alt.Tooltip("accuracy:Q", format=".1%")],
        )
      )
      st.altair_chart(style(chart), width="stretch")
    per_diff = pd.DataFrame(dashboard.breakdown(records, "difficulty"))
    st.dataframe(
      per_diff,
      hide_index=True,
      width="stretch",
      column_config={
        "accuracy": st.column_config.NumberColumn(format="percent"),
        "low": st.column_config.NumberColumn(format="percent"),
        "high": st.column_config.NumberColumn(format="percent"),
      },
    )

# ---- query log ----------------------------------------------------------------------------

with log_tab:
  cols = st.columns(3)
  known = sorted(r["db_id"] for r in store.by_database())
  db_filter = cols[0].selectbox("Database", ["all", *known])
  status_filter = cols[1].selectbox("Outcome", ["all", *OUTCOMES])
  limit = cols[2].number_input("Rows", 10, 1000, 200, step=50)
  rows = store.recent(
    int(limit),
    db_id=None if db_filter == "all" else db_filter,
    status=None if status_filter == "all" else status_filter,
  )
  if not rows:
    st.info("No questions match.")
  else:
    log = pd.DataFrame(rows)
    view = log[
      [
        "created_at",
        "db_id",
        "question",
        "status",
        "confidence",
        "cost_usd",
        "latency_s",
        "feedback",
      ]
    ]
    picked = st.dataframe(
      view,
      hide_index=True,
      width="stretch",
      on_select="rerun",
      selection_mode="single-row",
      column_config={
        "created_at": st.column_config.TextColumn("time (UTC)"),
        "confidence": st.column_config.NumberColumn(format="percent"),
        "cost_usd": st.column_config.NumberColumn("cost", format="$%.4f"),
        "latency_s": st.column_config.NumberColumn("seconds", format="%.1f"),
        "feedback": st.column_config.NumberColumn("👍/👎"),
      },
    )
    selected = picked.selection.rows if picked and picked.selection else []
    if selected:
      row = log.iloc[selected[0]]
      st.markdown(f"**{row['question']}**")
      st.caption(f"{pretty_db(row['db_id'])} · {row['status']} · id {row['id']}")
      if row["clarifying_question"]:
        st.markdown(f"Asked back: *{row['clarifying_question']}*")
      if row["clarification"]:
        st.markdown(f"User's answer: *{row['clarification']}*")
      if row["answer"]:
        st.markdown(row["answer"])
      if row["sql"]:
        st.code(row["sql"], language="sql")
      if row["feedback_note"]:
        st.markdown(f"Feedback note: {row['feedback_note']}")
      if row["error"]:
        st.error(row["error"])
