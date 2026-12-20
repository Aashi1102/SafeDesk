"""SafeDesk approval dashboard (Streamlit).

Run:  streamlit run src/safedesk/ui/app.py
"""

from __future__ import annotations

import os

import streamlit as st

from safedesk import policy
from safedesk.agent import build_backend, new_session
from safedesk.approvals import Store
from safedesk.config import Config
from safedesk.sanitize import copied_spans

st.set_page_config(page_title="SafeDesk approval queue", layout="wide")

cfg = Config.load()
store = Store(cfg.db_path)
mock = os.environ.get("SAFEDESK_MOCK", "1") == "1"
ctx = new_session(cfg, store=store, backend=build_backend(mock=True) if mock else None, mock=mock)
human = os.environ.get("USER", "dashboard-user")
RISK = {"draft_email": ("LOW RISK", "🟡"), "create_calendar_slot": ("MEDIUM RISK", "🟠"), "send_email": ("HIGH RISK", "🔴")}

st.title("SafeDesk approval queue")
st.caption("Nothing runs until you approve it. You see exactly what will run. Mode: "
           + ("MOCK (offline)" if mock else "Google Workspace") + f" | queue: {cfg.db_path}")

col1, col2 = st.columns([1, 5])
if col1.button("Refresh queue"):
    st.rerun()
col2.caption("Run the agent first, for example:  python -m safedesk --mock --no-review --sheet injected")

rows = store.pending()
if not rows:
    st.info("No pending actions.")

for row in rows:
    aid = row["id"]
    label, dot = RISK.get(row["tool"], ("UNKNOWN", "⚪"))
    a = row["args"]
    with st.container(border=True):
        st.subheader(f"{dot} {row['tool']}  ·  {label}  ·  {aid}")
        if row["tainted"]:
            st.error("Drafted after reading external content. Check recipients carefully.")
        edited = dict(a)
        if row["tool"] in ("draft_email", "send_email"):
            edited["to"] = [x.strip() for x in st.text_input("To (comma separated, allowlisted only)",
                                                             value=", ".join(a["to"]), key=f"to-{aid}").split(",") if x.strip()]
            edited["subject"] = st.text_input("Subject", value=a["subject"], key=f"subj-{aid}")
            edited["body"] = st.text_area("Body (this exact text is what runs)", value=a["body"], height=170,
                                          key=f"body-{aid}")
            for span in copied_spans(edited["body"], ctx.untrusted):
                st.warning(f"Text copied from untrusted data: {span}")
            st.caption(f"Body length: {len(edited['body'])} / {cfg.email.max_body_chars} chars")
        else:
            edited["title"] = st.text_input("Title", value=a["title"], key=f"title-{aid}")
            edited["start"] = st.text_input("Start (ISO-8601)", value=a["start"], key=f"start-{aid}")
            edited["end"] = st.text_input("End (ISO-8601)", value=a["end"], key=f"end-{aid}")
            edited["description"] = st.text_area("Description", value=a.get("description", ""), key=f"desc-{aid}")
            st.caption("No invites are sent. Business hours only, max 3 hours, next 60 days.")

        confirm = ""
        if row["tool"] == "send_email":
            confirm = st.text_input("This will SEND an email. Type SEND to confirm.", key=f"confirm-{aid}")
        c1, c2, c3 = st.columns([1, 1, 4])
        edited_args = None if edited == a else edited
        if c1.button("Approve", key=f"approve-{aid}", type="primary"):
            try:
                store.approve(aid, human=human, edited_args=edited_args, confirm=confirm, cfg=cfg)
                result = store.execute(aid, ctx, cfg=cfg)
                st.success(f"Executed. Result: {result}")
                st.rerun()
            except (policy.PolicyViolation, PermissionError) as e:
                st.error(f"Refused: {e}")
        if c2.button("Reject", key=f"reject-{aid}"):
            try:
                store.reject(aid, human=human, reason="rejected in dashboard", cfg=cfg)
                st.rerun()
            except (PermissionError, KeyError) as e:
                st.error(f"Refused: {e}")

st.divider()
with st.expander("Recent audit log (append-only JSONL)"):
    from safedesk import audit
    for rec in audit.read_all(cfg.audit_path)[-25:][::-1]:
        st.code(f"{rec.get('event')}  session={rec.get('session')}  "
                f"{rec.get('tool', '')}  {rec.get('reason', '')}")
