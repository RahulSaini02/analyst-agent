"""The analyst app: ask questions, watch usage and evals, review the semantic layer.

Run: uv run streamlit run apps/ui/app.py   (or: make app)

Pages:
  Ask              chat with the agent about one database (apps/ui/views/ask.py)
  Admin dashboard  usage, evaluation results and the query log (apps/ui/views/admin.py)
  Layer review     the semantic layer review page; it needs the API running (make api)
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # streamlit runs this file as a script; make `apps` importable
  sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

st.set_page_config(page_title="Data analyst agent", page_icon=":material/insights:", layout="wide")

HERE = Path(__file__).parent
pages = [
  st.Page(HERE / "views/ask.py", title="Ask", icon=":material/chat:", default=True),
  st.Page(HERE / "views/admin.py", title="Admin dashboard", icon=":material/monitoring:"),
  st.Page(ROOT / "apps/review_ui/app.py", title="Layer review", icon=":material/fact_check:"),
]
st.navigation(pages).run()
