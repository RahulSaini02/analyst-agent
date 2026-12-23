"""Ask page: a chat with the analyst about one database.

Each answer shows how sure the agent is (how many candidate queries agreed), a plain-English
answer, the result table (and a chart when the shape suits one), and the SQL behind it. When the
agent is unsure it asks one question back instead of guessing; the user answers in the chat box
or skips and gets the best guess, flagged.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict

import altair as alt
import pandas as pd
import streamlit as st

from apps.ui.common import (
  BLUE,
  badge,
  example_questions,
  fmt_cost,
  get_service,
  pretty_db,
  style,
  unique_columns,
)

svc = get_service()
databases = {d["db_id"]: d for d in svc.databases()}
if not databases:
  st.error("No database has a semantic layer yet, so there is nothing to ask about.")
  st.stop()

state = st.session_state
state.setdefault("session_id", uuid.uuid4().hex[:12])
state.setdefault("chats", {})  # db_id -> list of messages
state.setdefault("pending", {})  # db_id -> query id of an unanswered clarifying question
state.setdefault("queued", None)
state.setdefault("refine", {})  # db_id -> query id of a flagged answer with an optional question

# ---- sidebar ------------------------------------------------------------------------------

with st.sidebar:
  db_id = st.selectbox("Database", list(databases), format_func=pretty_db, key="db_id")
  tables = databases[db_id]["tables"]
  with st.expander(f"{len(tables)} tables in this database"):
    for table in tables:
      st.markdown(f"**{table['name']}** · {table['columns']} columns")
      if table["description"]:
        st.caption(table["description"])
  if st.button("New conversation", icon=":material/add_comment:", width="stretch"):
    state.chats[db_id] = []
    state.pending.pop(db_id, None)
    state.refine.pop(db_id, None)
    st.rerun()
  st.divider()
  settings = svc.settings()
  agree = (
    "all of them agree"
    if settings["threshold"] >= 1
    else (f"at least {settings['threshold']:.0%} of them agree")
  )
  after = (
    "otherwise asks you one question first"
    if settings["asks_when_unsure"]
    else ("otherwise flags the answer and offers a question to refine it")
  )
  st.caption(
    f"Model `{settings['model']}` · {settings['candidates']} candidate queries per question · "
    f"answers without a flag when {agree}, {after}."
  )

messages: list[dict] = state.chats.setdefault(db_id, [])

# ---- rendering ----------------------------------------------------------------------------


def auto_chart(df: pd.DataFrame) -> alt.Chart | None:
  """A bar chart when the result has exactly one number column, some label columns and 2 to 40
  rows. Several label columns (first and last name) are joined into one label."""
  if not 2 <= len(df) <= 40 or df.shape[1] < 2:
    return None
  numeric = [
    c
    for c in df.columns
    if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])
  ]
  labels = [c for c in df.columns if c not in numeric]
  if len(numeric) != 1 or not labels or len(labels) > 3:
    return None
  value = numeric[0]
  data = pd.DataFrame(
    {
      "label": df[labels].astype(str).agg(" ".join, axis=1),
      value: df[value],
    }
  )
  if data["label"].duplicated().any():
    return None  # repeated labels would merge bars and mislead
  bars = (
    alt.Chart(data)
    .mark_bar(color=BLUE, cornerRadiusEnd=4, size=14)
    .encode(
      x=alt.X(f"{value}:Q", title=value),
      y=alt.Y("label:N", sort="-x", title=None),
      tooltip=[
        alt.Tooltip("label:N", title=" / ".join(labels)),
        alt.Tooltip(f"{value}:Q", format=",.4~f"),
      ],
    )
  )
  return style(bars, height=max(120, 26 * len(data)))


def friendly_steps(answer: dict) -> list[str]:
  """The run's steps in plain words (the trace keeps the technical detail)."""
  lines = []
  for step in answer["steps"]:
    data, seconds = step.get("data") or {}, step.get("latency_s", 0.0)
    if step["node"] == "candidates":
      k, groups = data.get("k", 0), data.get("groups") or []
      agree = len(groups[0]) if groups else 0
      fixed = sum(1 for c in data.get("candidates", []) if c.get("repaired"))
      text = f"Wrote {k} candidate queries and ran them: {agree} of {k} returned the same result"
      if len(groups) > 1:
        text += f", the others gave {len(groups) - 1} different result(s)"
      if fixed:
        text += f"; {fixed} failed at first and were fixed"
      lines.append(f"{text} ({seconds:.1f}s)")
    elif step["node"] == "finish" and data.get("gate") and data.get("action") == "ask":
      lines.append("Not all candidates agreed, so I asked you one question")
    elif step["node"] == "narrate":
      note = ""
      if data.get("fallback"):
        note = " (template used: the draft cited numbers not in the result)"
      lines.append(f"Wrote the answer in plain English{note} ({seconds:.1f}s)")
  return lines


def send_feedback(query_id: str, key: str) -> None:
  value = state.get(key)
  if value is not None:
    svc.feedback(query_id, 1 if value == 1 else -1)


def refine_form(answer: dict) -> None:
  """Under a flagged answer: the agent's optional question, and a box to answer it."""
  st.info(
    f"**Not all candidate queries agreed.** You can help me refine this: "
    f"{answer['clarifying_question']}",
    icon=":material/help:",
  )
  with st.form(key=f"refine_{answer['query_id']}", clear_on_submit=True, border=False):
    reply = st.text_input("Your answer", placeholder="Type your answer to refine the result")
    if st.form_submit_button("Refine the answer", icon=":material/refresh:") and reply.strip():
      messages.append({"role": "user", "content": reply})
      with st.spinner("Running the candidate queries again with your answer..."):
        refined = svc.clarify(answer["query_id"], reply)
      state.refine.pop(db_id, None)
      messages.append({"role": "assistant", "answer": asdict(refined)})
      st.rerun()


def render_answer(answer: dict) -> None:
  status = answer["status"]
  badge(status, answer["confidence"], answer["agreement"], answer["candidates"])
  if status == "clarify":
    st.info(f"**Before I answer, one question:** {answer['text']}", icon=":material/help:")
  elif status in ("failed", "abstained", "error"):
    st.warning(answer["text"], icon=":material/report:")
  else:
    st.markdown(answer["text"])

  if answer["rows"]:
    df = pd.DataFrame(answer["rows"], columns=unique_columns(answer["columns"]))
    chart = auto_chart(df)
    if chart is not None:
      table_tab, chart_tab = st.tabs(["Table", "Chart"])
      with table_tab:
        st.dataframe(df, hide_index=True, width="stretch")
      with chart_tab:
        st.altair_chart(chart, width="stretch")
    else:
      st.dataframe(df, hide_index=True, width="stretch")
    shown = f"first {len(df)} of " if answer["truncated"] else ""
    left, right = st.columns([3, 1])
    left.caption(f"{shown}{answer['row_count']:,} rows")
    right.download_button(
      "Download CSV",
      df.to_csv(index=False).encode(),
      file_name=f"answer_{answer['query_id']}.csv",
      mime="text/csv",
      key=f"dl_{answer['query_id']}",
      icon=":material/download:",
    )

  if answer["sql"] or answer["steps"]:
    with st.expander("How I got this answer"):
      if answer["sql"]:
        st.code(answer["sql"], language="sql")
      if answer["used_clarifications"]:
        st.markdown("**Earlier answers I reused**")
        for item in answer["used_clarifications"]:
          st.markdown(f"- {item['question']} → *{item['answer']}*")
      if answer["notes"]:
        st.markdown("**Checks and doubts**")
        for note in answer["notes"]:
          st.markdown(f"- {note}")
      for line in friendly_steps(answer):
        st.caption(line)
      st.caption(
        f"Model {answer['model'] or 'n/a'} · cost {fmt_cost(answer['cost_usd'])} · "
        f"{answer['latency_s']:.1f}s · query id {answer['query_id']}"
      )

  if status in ("answered", "low_confidence"):
    key = f"fb_{answer['query_id']}"
    st.feedback("thumbs", key=key, on_change=send_feedback, args=(answer["query_id"], key))
  if status == "low_confidence" and state.refine.get(db_id) == answer["query_id"]:
    refine_form(answer)


def show(message: dict) -> None:
  with st.chat_message(message["role"]):
    if message["role"] == "user":
      st.markdown(message["content"])
    else:
      render_answer(message["answer"])


# ---- page ---------------------------------------------------------------------------------

st.title("Ask your data")
st.caption(
  f"{pretty_db(db_id)}. Ask in plain English. The agent writes several SQL queries, runs them "
  "and compares the results. When they disagree it tells you, and asks what you meant."
)

for message in messages:
  show(message)

pending_id = state.pending.get(db_id)
if not messages:
  examples = example_questions(db_id)
  if examples:
    st.markdown("**Try one of these**")
    for i, text in enumerate(examples):
      if st.button(text, key=f"ex_{db_id}_{i}", icon=":material/chat:"):
        state.queued = text
        st.rerun()

if pending_id:
  if st.button("Skip the question and give me your best guess", icon=":material/fast_forward:"):
    with st.spinner("Returning the best attempt, flagged..."):
      answer = svc.answer_anyway(pending_id)
    state.pending.pop(db_id, None)
    messages.append({"role": "user", "content": "*(skipped the question)*"})
    messages.append({"role": "assistant", "answer": asdict(answer)})
    st.rerun()

placeholder = "Answer the question above..." if pending_id else "Ask a question about this data"
typed = st.chat_input(placeholder)
text = typed or state.queued
state.queued = None

if text:
  message = {"role": "user", "content": text}
  messages.append(message)
  show(message)
  with st.chat_message("assistant"):
    with st.spinner("Writing candidate queries, running them and comparing the results..."):
      if pending_id:
        answer = svc.clarify(pending_id, text)
        state.pending.pop(db_id, None)
      else:
        answer = svc.ask(db_id, text, session_id=state.session_id)
  if answer.status == "clarify":
    state.pending[db_id] = answer.query_id
  state.refine.pop(db_id, None)
  if answer.status == "low_confidence" and answer.clarifying_question:
    state.refine[db_id] = answer.query_id
  messages.append({"role": "assistant", "answer": asdict(answer)})
  st.rerun()
