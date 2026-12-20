"""Streamlit page for reviewing the drafted semantic layer (T9.2).

It holds no review logic: every read and write goes through the REST API, so a client can
replace this page with their own tool. Run: uv run streamlit run apps/review_ui/app.py
"""

from __future__ import annotations

import os

import httpx
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Semantic layer review", layout="wide")
CLIENT_NAME = "streamlit-review-ui"
PAST = {"accept": "Accepted", "reject": "Rejected"}
BADGE = {"low": "🔴 low", "medium": "🟠 medium", "high": "🟢 high"}
STATUS_ICON = {"unreviewed": "⏳ unreviewed", "approved": "✅ approved", "rejected": "⛔ rejected"}


# ---- API access ---------------------------------------------------------------------------


def call(method: str, path: str, **kwargs):
    headers = {"X-API-Key": st.session_state.api_key} if st.session_state.api_key else {}
    try:
        response = httpx.request(
            method,
            st.session_state.api_url.rstrip("/") + path,
            headers=headers,
            timeout=20,
            **kwargs,
        )
    except httpx.HTTPError as error:
        st.error(f"Cannot reach the API at {st.session_state.api_url}: {error}")
        st.stop()
    if response.status_code >= 400:
        detail = response.json().get("detail", response.text) if response.content else ""
        return None, f"{response.status_code}: {detail}"
    return response.json(), None


def get(path: str, **params):
    data, error = call("GET", path, params={k: v for k, v in params.items() if v})
    if error:
        st.error(error)
        st.stop()
    return data


# ---- sidebar: connection and reviewer identity ----------------------------------------------

st.session_state.setdefault("api_url", os.environ.get("REVIEW_API_URL", "http://127.0.0.1:8000"))
st.session_state.setdefault("api_key", os.environ.get("REVIEW_API_KEY", ""))
with st.sidebar:
    st.header("Reviewer")
    reviewer_name = st.text_input("Your name (required)")
    reviewer_id = st.text_input("Email or employee id")
    reviewer_role = st.text_input("Role", placeholder="data steward")
    st.caption(
        "Every decision is stored with this identity, a UTC timestamp and the old and new entry."
    )
    st.divider()
    st.header("API connection")
    st.text_input("API URL", key="api_url")
    st.text_input("API key (if required)", key="api_key", type="password")

reviewer = {
    "name": reviewer_name.strip(),
    "id": reviewer_id.strip() or None,
    "role": reviewer_role.strip() or None,
}

# ---- database picker and progress -----------------------------------------------------------

st.title("Semantic layer review")
databases = get("/v1/databases")
if not databases:
    st.warning("The API returned no databases.")
    st.stop()
by_name = {d["db"]: d for d in databases}
db = st.selectbox(
    "Database",
    list(by_name),
    format_func=lambda n: (
        f"{n}   ({by_name[n]['unreviewed']} to review of "
        f"{by_name[n]['unreviewed'] + by_name[n]['approved'] + by_name[n]['rejected']})"
    ),
)
counts = by_name[db]
timing = get(f"/v1/databases/{db}/review-time")
cols = st.columns(5)
cols[0].metric("Unreviewed", counts["unreviewed"])
cols[1].metric("Approved", counts["approved"])
cols[2].metric("Rejected", counts["rejected"])
cols[3].metric("Decisions logged", timing["decisions"])
cols[4].metric(
    "Active review time", f"{timing['active_seconds'] // 60} min {timing['active_seconds'] % 60} s"
)
review_tab, audit_tab = st.tabs(["Review", "Audit log"])

# ---- audit tab (built before the review tab, whose st.stop() calls would otherwise hide it) ----

with audit_tab:
    events = get("/v1/audit", db=db, limit=200)
    if st.button("Verify the audit log has not been edited"):
        check = get("/v1/audit/verify")
        if check["ok"]:
            st.success(f"Hash chain intact ({check['events']} events)")
        else:
            st.error(f"Hash chain BROKEN at event {check['first_broken_index']}")
    if not events:
        st.info("No decisions logged for this database yet.")
    else:
        st.dataframe(
            pd.DataFrame(
                {
                    "time (UTC)": [e["timestamp"] for e in events],
                    "reviewer": [e["reviewer"]["name"] for e in events],
                    "id": [e["reviewer"]["id"] for e in events],
                    "role": [e["reviewer"]["role"] for e in events],
                    "action": [e["action"] for e in events],
                    "entry": [
                        f"{e['entry']['table']}.{e['entry']['name']} ({e['entry']['kind']})"
                        for e in events
                    ],
                    "note": [e["note"] for e in events],
                    "client": [e["client"] for e in events],
                }
            ),
            hide_index=True,
            width="stretch",
        )
        with st.expander("Full record of the latest event (before and after)"):
            st.json(events[0])

# ---- review tab -----------------------------------------------------------------------------

with review_tab:
    f1, f2, f3, f4 = st.columns(4)
    status = f1.selectbox("Status", ["unreviewed", "approved", "rejected", "all"])
    confidence = f2.selectbox("AI confidence", ["all", "low", "medium", "high"])
    kind = f3.selectbox("Kind", ["all", "column", "table", "metric"])
    tables = sorted({e["table"] for e in get(f"/v1/databases/{db}/entries")})
    table = f4.selectbox("Table", ["all", *tables])
    rows = get(
        f"/v1/databases/{db}/entries",
        status=None if status == "all" else status,
        confidence=None if confidence == "all" else confidence,
        kind=None if kind == "all" else kind,
        table=None if table == "all" else table,
    )
    if not rows:
        st.success(
            "Nothing matches these filters. Change the status filter to see reviewed entries."
        )
        st.stop()

    frame = pd.DataFrame(
        {
            "table": [r["table"] for r in rows],
            "kind": [r["kind"] for r in rows],
            "name": [r["name"] for r in rows],
            "AI confidence": [BADGE[r["confidence"]] for r in rows],
            "status": [STATUS_ICON[r["status"]] for r in rows],
            "profiler flags": [", ".join(r["profile_flags"]) for r in rows],
            "AI description": [r["description"] for r in rows],
        }
    )
    st.caption(
        f"{len(rows)} entries, lowest AI confidence first. Tick rows to select them: "
        "one row opens it below, several rows can be decided together."
    )
    picked = st.dataframe(
        frame,
        on_select="rerun",
        selection_mode="multi-row",
        hide_index=True,
        height=240,
        width="stretch",
    )
    selected = [rows[i] for i in picked.selection.rows if i < len(rows)]

    if st.session_state.get("flash"):
        kind_, text = st.session_state.pop("flash")
        (st.success if kind_ == "ok" else st.warning)(text)

    rnd = st.session_state.setdefault("bulk_round", 0)
    with st.expander("Review many at once", expanded=len(selected) > 1):
        scopes = {f"All {len(rows)} entries matching the filters above": rows}
        if selected:
            scopes = {f"The {len(selected)} ticked rows": selected, **scopes}
        scope_name = st.radio("Apply to", list(scopes), horizontal=True)
        scope = scopes[scope_name]
        mix = pd.Series([r["confidence"] for r in scope]).value_counts()
        st.caption(
            "AI confidence in this group: "
            + ", ".join(f"{n} {level}" for level, n in mix.items())
            + ". Low-confidence entries are the ones most worth reading one by one."
        )
        bulk_note = st.text_input(
            "Reviewer note for all of them (saved in the audit log)", key=f"bulk_note_{rnd}"
        )
        confirmed = st.checkbox(
            f"I checked these {len(scope)} entries against the evidence", key=f"bulk_confirm_{rnd}"
        )
        ready = bool(reviewer["name"]) and confirmed
        c1, c2 = st.columns(2)
        bulk_action = None
        if c1.button(f"✅ Accept {len(scope)}", disabled=not ready, width="stretch"):
            bulk_action = "accept"
        if c2.button(f"⛔ Reject {len(scope)}", disabled=not ready, width="stretch"):
            bulk_action = "reject"
        if not reviewer["name"]:
            st.info("Enter your name in the sidebar to enable these buttons.")
        if bulk_action:
            result, error = call(
                "POST",
                "/v1/decisions/bulk",
                json={
                    "reviewer": reviewer,
                    "action": bulk_action,
                    "note": bulk_note,
                    "client": CLIENT_NAME,
                    "items": [
                        {k: r[k] for k in ("db", "table", "kind", "name")}
                        | {"expected_version": r["version"]}
                        for r in scope
                    ],
                },
            )
            if error and error.startswith("404"):
                st.error(
                    "The API does not have the bulk endpoint, so it is running older code. "
                    "Restart it (stop `make api`, then run it again). Nothing was changed."
                )
            elif error:
                st.error(error)
            else:
                text = f"{PAST[bulk_action]} {result['succeeded']} of {result['total']} entries."
                bad = [r for r in result["results"] if not r["ok"]]
                if bad:
                    text += " Skipped: " + "; ".join(
                        f"{r['table']}.{r['name']} ({r['error']})" for r in bad[:5]
                    )
                st.session_state["bulk_round"] = rnd + 1  # fresh note and checkbox next time
                st.session_state["flash"] = ("warn" if bad else "ok", text)
                st.rerun()

    row = selected[0] if selected else rows[0]
    if len(selected) > 1:
        st.caption(f"Showing the first of {len(selected)} ticked rows below.")
    entry = get(f"/v1/databases/{db}/tables/{row['table']}/entries/{row['kind']}/{row['name']}")
    draft, evidence = entry["draft"], entry["evidence"]

    st.divider()
    st.subheader(f"{row['table']}  ·  {row['kind']}  ·  {row['name']}")
    left, right = st.columns(2)

    with left:
        st.markdown("#### What the AI drafted")
        st.markdown(f"**Description:** {draft['description']}")
        if draft.get("notes"):
            st.markdown(f"**Notes:** {draft['notes']}")
        if draft.get("sql"):
            st.code(draft["sql"], language="sql")
        if draft.get("values"):
            st.markdown("**Value meanings**")
            st.dataframe(
                pd.DataFrame(
                    {
                        "stored value": list(draft["values"]),
                        "meaning": list(draft["values"].values()),
                    }
                ),
                hide_index=True,
                width="stretch",
            )
        st.caption(f"AI confidence: {BADGE[draft['confidence']]}   ·   source: {draft['source']}")

    with right:
        st.markdown("#### Evidence from the data")
        if row["kind"] == "column" and evidence:
            m = st.columns(4)
            m[0].metric("Type", evidence["type"])
            m[1].metric("Rows", f"{evidence['row_count']:,}")
            m[2].metric("Distinct", f"{evidence['distinct_count']:,}")
            m[3].metric("Null rate", f"{evidence['null_rate']:.1%}")
            for flag in evidence["flags"]:
                shown = {k: v for k, v in flag.items() if k not in ("flag", "examples")}
                st.warning(f"Profiler flag **{flag['flag']}**  {shown}")
            total = max(evidence["row_count"], 1)
            st.markdown("**Most frequent values**")
            st.dataframe(
                pd.DataFrame(
                    [{"value": v, "rows": n, "share": n / total} for v, n in evidence["top_values"]]
                ),
                hide_index=True,
                width="stretch",
                column_config={
                    "share": st.column_config.ProgressColumn(
                        format="percent", min_value=0, max_value=1
                    )
                },
            )
            st.markdown("**Random sample of distinct values**")
            st.code("\n".join(evidence["samples"]) or "(none)")
        elif row["kind"] == "table" and evidence:
            st.metric("Rows", f"{evidence['row_count']:,}")
            st.markdown("**Columns:** " + ", ".join(f"`{c}`" for c in evidence["columns"]))
        else:
            st.info(
                "No profile evidence for this entry. Check it with the SQL scripts in scripts/."
            )

    # ---- decision form ----
    st.markdown("#### Your decision")
    with st.form(f"decision-{db}-{row['table']}-{row['kind']}-{row['name']}-{entry['version']}"):
        new_desc = st.text_area("Description", draft["description"])
        new_notes = new_sql = new_values = None
        if row["kind"] == "column":
            new_notes = st.text_area("Notes for SQL writers", draft.get("notes", ""))
            st.caption("Value meanings: add, change or delete rows")
            new_values = st.data_editor(
                pd.DataFrame(
                    {
                        "stored value": list(draft["values"]),
                        "meaning": list(draft["values"].values()),
                    }
                ),
                num_rows="dynamic",
                hide_index=True,
                width="stretch",
            )
        if row["kind"] == "metric":
            new_sql = st.text_area("SQL", draft["sql"])
        levels = ["low", "medium", "high"]
        new_conf = st.selectbox(
            "Confidence after your review", levels, index=levels.index(draft["confidence"])
        )
        note = st.text_input(
            "Reviewer note (saved in the audit log)",
            placeholder="e.g. checked in psql, matches the data",
        )
        b1, b2, b3 = st.columns(3)
        accept = b1.form_submit_button(
            "✅ Accept as drafted", width="stretch", disabled=not reviewer["name"]
        )
        edit = b2.form_submit_button(
            "✏️ Save my edits and approve", width="stretch", disabled=not reviewer["name"]
        )
        reject = b3.form_submit_button("⛔ Reject", width="stretch", disabled=not reviewer["name"])
    if not reviewer["name"]:
        st.info("Enter your name in the sidebar to enable the decision buttons.")

    if accept or edit or reject:
        changes = {}
        if edit:
            if new_desc != draft["description"]:
                changes["description"] = new_desc
            if new_notes is not None and new_notes != draft.get("notes", ""):
                changes["notes"] = new_notes
            if new_sql is not None and new_sql != draft["sql"]:
                changes["sql"] = new_sql
            if new_values is not None:
                edited = {
                    str(r["stored value"]): str(r["meaning"])
                    for _, r in new_values.dropna().iterrows()
                }
                if edited != draft["values"]:
                    changes["values"] = edited
            if new_conf != draft["confidence"]:
                changes["confidence"] = new_conf
            if not changes:
                st.warning("You changed nothing. Use Accept as drafted, or edit a field first.")
                st.stop()
        result, error = call(
            "POST",
            "/v1/decisions",
            json={
                "reviewer": reviewer,
                "db": db,
                "table": row["table"],
                "kind": row["kind"],
                "name": row["name"],
                "action": "reject" if reject else "edit" if edit else "accept",
                "expected_version": entry["version"],
                "changes": changes or None,
                "note": note,
                "client": CLIENT_NAME,
            },
        )
        if error:
            st.error(error)
        else:
            st.toast(f"Saved: {result['action']} {row['table']}.{row['name']}", icon="✅")
            st.rerun()
