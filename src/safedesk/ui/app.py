"""SafeDesk dashboard (Streamlit).

Pages: Workspace, Approval Queue, Security Alerts, Audit Logs, Settings, Help & Docs.
Nothing runs until a human presses Approve.

Run:  streamlit run src/safedesk/ui/app.py
"""

from __future__ import annotations

import html
import os
from collections import Counter
from datetime import date, datetime

import streamlit as st

from safedesk import audit, policy  # noqa: F401
from safedesk.agent import new_session, run_agent
from safedesk.approvals import Store
from safedesk.config import Config
from safedesk.llm import api_key_env
from safedesk.sanitize import copied_spans
from safedesk.tools import READ_TOOLS

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

st.set_page_config(page_title="SafeDesk", page_icon="🛡️", layout="wide", initial_sidebar_state="expanded")

cfg = Config.load()
store = Store(cfg.db_path)
human = os.environ.get("USER") or os.environ.get("USERNAME") or "dashboard-user"
user_name = os.environ.get("SAFEDESK_USER", "Aashi") or "Aashi"

env_mock = os.environ.get("SAFEDESK_MOCK", "").strip().lower() in ("1", "true", "yes")
has_key = bool(os.environ.get(api_key_env(cfg.provider)))
default_mock = env_mock or not has_key
if "real_mode" not in st.session_state:
    st.session_state["real_mode"] = not default_mock
real = st.session_state["real_mode"]
mock = not real

PAGES = ["workspace", "approvals", "security", "audit", "settings", "help"]
NAV = [
    ("workspace", "Workspace", "home"),
    ("approvals", "Approval Queue", "check_box"),
    ("security", "Security Alerts", "warning"),
    ("audit", "Audit Logs", "description"),
]

ACTION_TITLE = {
    "draft_email": "📝 Create an email draft",
    "send_email": "📨 Send an email",
    "create_calendar_slot": "📅 Add a calendar event",
}
READ_LABEL = {"read_sheet": "Read sheet", "check_free_busy": "Check calendar"}
WRITE_LABEL = {
    "draft_email": "Draft email",
    "send_email": "Send email",
    "create_calendar_slot": "Create calendar slot",
}
STATUS_MAP = {
    "EXECUTED": ("Completed", "green"),
    "APPROVED": ("Approved", "green"),
    "PENDING": ("Pending Approval", "amber"),
    "REJECTED": ("Rejected", "gray"),
    "FAILED": ("Failed", "red"),
}

ICON = {
    "play": '<svg width="18" height="18" viewBox="0 0 24 24"><path d="M6 4l14 8-14 8z" fill="currentColor"/></svg>',
    "clock": '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
    "alert": '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l10 18H2z"/><path d="M12 10v4"/><circle cx="12" cy="17" r=".5" fill="currentColor"/></svg>',
    "check": '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/></svg>',
    "bell": '<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9a6 6 0 1112 0c0 5 2 6 2 6H4s2-1 2-6z"/><path d="M10 20a2 2 0 004 0"/></svg>',
    "flask": '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 3h6"/><path d="M10 3v6l-5 9a2 2 0 002 3h10a2 2 0 002-3l-5-9V3"/><path d="M7.5 15h9"/></svg>',
    "shield": '<svg width="34" height="34" viewBox="0 0 24 24"><path d="M12 2l8 3v6c0 5-3.5 8.5-8 11-4.5-2.5-8-6-8-11V5z" fill="#1f8a5b"/><path d="M8.5 12l2.5 2.5 4.5-5" stroke="#fff" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>',
}

CSS = """
<style>
.stApp{ background:#f3f6f4; color:#17251d; font-family:"Segoe UI",system-ui,-apple-system,"Helvetica Neue",Arial,sans-serif; }
header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"], [data-testid="stStatusWidget"], #MainMenu, footer{ display:none !important; }
.block-container{ padding:1.2rem 2rem 2.5rem !important; max-width:1080px; }
p{ margin:0; }
/* ---------- sidebar ---------- */
section[data-testid="stSidebar"]{ background:#fff !important; border-right:1px solid #e6ede8; width:258px !important; min-width:258px !important; max-width:258px !important; }
section[data-testid="stSidebar"] > div{ width:258px !important; background:#fff; }
[data-testid="stSidebarHeader"]{ display:none; }
[data-testid="stSidebarUserContent"]{ padding:1rem .75rem .9rem .75rem !important; display:flex; flex-direction:column; min-height:100vh; }
[data-testid="stSidebarUserContent"] > div{ flex:1; display:flex; flex-direction:column; }
[data-testid="stSidebarUserContent"] > div > div{ flex:1; }
.brand{ display:flex; align-items:center; gap:.65rem; padding:.1rem .35rem 1rem .35rem; }
.brand-name{ font-size:1.25rem; font-weight:800; color:#14532d; line-height:1.1; letter-spacing:-.01em; }
.brand-sub{ font-size:.6rem; color:#7a8a81; font-weight:500; margin-top:2px; white-space:nowrap; }
[data-testid="stSidebar"] .stButton{ margin:0; }
[data-testid="stSidebar"] button{ justify-content:flex-start !important; background:transparent !important; border:none !important; color:#2c3d33 !important; font-weight:500 !important; border-radius:10px !important; min-height:2.4rem !important; padding:.35rem .7rem !important; box-shadow:none !important; position:relative; }
[data-testid="stSidebar"] button > div{ display:flex !important; align-items:center !important; justify-content:flex-start !important; gap:.55rem !important; width:100%; flex-direction:row !important; }
[data-testid="stSidebar"] button > div > span{ display:inline-flex !important; align-items:center; gap:.55rem; flex-direction:row !important; }
[data-testid="stSidebar"] button p{ text-align:left !important; }
[data-testid="stSidebar"] button:hover{ background:#eef5f0 !important; color:#17251d !important; }
[data-testid="stSidebar"] button [data-testid="stIconMaterial"]{ color:inherit !important; }
[data-testid="stSidebar"] [data-testid="stBaseButton-primary"]{ background:#dff1e5 !important; color:#1c7a4c !important; font-weight:700 !important; }
[data-testid="stSidebar"] button::after{ position:absolute; right:.65rem; top:50%; transform:translateY(-50%); font-size:.68rem; font-weight:700; padding:.08rem .45rem; border-radius:99px; line-height:1.4; }
.st-key-nav_footer{ flex:0 0 auto !important; padding-top:.7rem; border-top:1px solid #edf2ee; }
[data-testid="stSidebarUserContent"] div:has(> .st-key-nav_footer){ display:flex !important; flex-direction:column; flex:1 1 auto !important; justify-content:flex-end; }
/* ---------- topbar ---------- */
.topbar{ display:flex; justify-content:space-between; align-items:flex-start; gap:1rem; margin-bottom:1rem; }
.greet{ font-size:1.6rem !important; font-weight:800 !important; margin:0 !important; color:#14231b !important; letter-spacing:-.01em; }
.greet-sub{ color:#6b7a72; font-size:.9rem; margin-top:.2rem; }
.top-right{ display:flex; align-items:center; gap:.7rem; }
.mode-pill{ display:inline-flex; align-items:center; gap:.35rem; background:#e3f3e8; color:#1c7a4c; border-radius:99px; padding:.35rem .8rem; font-size:.78rem; font-weight:600; border:1px solid #d3e9db; white-space:nowrap; }
.mode-pill.real{ background:#1f8a5b; color:#fff; border-color:#1f8a5b; }
.icon-btn{ width:34px; height:34px; border-radius:50%; display:flex; align-items:center; justify-content:center; color:#4c5d54; }
.avatar{ width:34px; height:34px; border-radius:50%; background:#14532d; color:#fff; font-size:.72rem; font-weight:700; display:flex; align-items:center; justify-content:center; }
/* ---------- stat cards ---------- */
.stat{ display:flex; align-items:center; gap:.85rem; border:1px solid #e6ede8; border-radius:14px; padding:.85rem 1rem; background:#fff; }
.stat-num{ font-size:1.45rem; font-weight:800; line-height:1.05; color:#14231b; }
.stat-lbl{ font-size:.74rem; color:#6b7a72; font-weight:500; }
.stat-ico{ width:38px; height:38px; border-radius:11px; display:flex; align-items:center; justify-content:center; flex:none; }
.stat.green{ background:#f4faf6; border-color:#e1efe6; }
.stat.green .stat-ico{ background:#dff1e5; color:#1f8a5b; }
.stat.amber{ background:#fffbf2; border-color:#f4e8cf; }
.stat.amber .stat-ico{ background:#fdeecf; color:#c07a00; }
.stat.red{ background:#fff7f6; border-color:#f6dfdc; }
.stat.red .stat-ico{ background:#fbe0dd; color:#c0392b; }
/* ---------- cards ---------- */
[class*="st-key-card_"]{ background:#fff !important; border:1px solid #e6ede8 !important; border-radius:16px !important; padding:1rem 1.15rem !important; box-shadow:0 1px 2px rgba(20,40,30,.03); }
.st-key-next_box{ background:#eaf5ee !important; border:none !important; border-radius:14px !important; padding:1rem 1.05rem !important; }
.card-title{ font-size:1rem; font-weight:700; color:#14231b; }
.card-head{ display:flex; align-items:center; gap:.6rem; margin-bottom:.55rem; }
.task-text{ font-size:.9rem; color:#22332a; margin-bottom:.7rem; line-height:1.45; }
.empty{ color:#7a8a81; font-size:.86rem; }
.empty-card{ background:#fff; border:1px solid #e6ede8; border-radius:16px; padding:1.4rem; color:#6b7a72; font-size:.88rem; }
/* ---------- pills ---------- */
.pill{ display:inline-block; border-radius:99px; padding:.16rem .6rem; font-size:.7rem; font-weight:700; white-space:nowrap; }
.pill.green{ background:#e3f5ea; color:#1c7a4c; }
.pill.amber{ background:#fff1d9; color:#995b00; }
.pill.red{ background:#fde3e1; color:#b3261e; }
.pill.gray{ background:#eef1ef; color:#58665d; }
/* ---------- checklist ---------- */
.ck-row{ display:flex; align-items:flex-start; gap:.55rem; padding:.28rem 0; }
.ck{ width:18px; height:18px; border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:.7rem; font-weight:800; flex:none; margin-top:1px; }
.ck.done{ background:#1f8a5b; color:#fff; }
.ck.todo{ border:1.6px solid #b8c7be; background:#fff; }
.ck.fail{ background:#c0392b; color:#fff; }
.ck-title{ font-size:.85rem; font-weight:600; color:#1d2e24; }
.ck-detail{ font-size:.74rem; color:#78877e; margin-top:1px; }
/* ---------- next action ---------- */
.na-title{ font-size:.9rem; font-weight:700; color:#14231b; margin-bottom:.3rem; }
.na-text{ font-size:.85rem; color:#3d4f45; margin-bottom:.75rem; line-height:1.4; }
/* ---------- recent activity ---------- */
.act-row{ display:grid; grid-template-columns:160px 1fr auto; align-items:center; gap:.6rem; padding:.55rem .2rem; border-top:1px solid #eef2ef; }
.act-row:first-child{ border-top:none; }
.act-time{ font-size:.76rem; color:#7a8a81; white-space:nowrap; }
.act-name{ font-size:.84rem; color:#1d2e24; font-weight:500; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.st-key-view_all button{ background:transparent !important; border:none !important; color:#1f8a5b !important; font-weight:600 !important; padding:0 !important; min-height:0 !important; justify-content:flex-end !important; box-shadow:none !important; }
/* ---------- pages ---------- */
.page-head{ margin-bottom:1rem; }
.page-title{ font-size:1.35rem; font-weight:800; color:#14231b; }
.page-sub{ color:#6b7a72; font-size:.85rem; margin-top:.15rem; }
.tbl{ width:100%; border-collapse:collapse; font-size:.82rem; }
.tbl th{ text-align:left; color:#7a8a81; font-weight:600; font-size:.7rem; text-transform:uppercase; letter-spacing:.03em; padding:.4rem .5rem; border-bottom:1px solid #eef2ef; }
.tbl td{ padding:.5rem; border-bottom:1px solid #f1f5f2; vertical-align:top; color:#22332a; }
.tbl tr:last-child td{ border-bottom:none; }
.muted{ color:#7a8a81; font-size:.78rem; }
.stForm{ border:none !important; padding:0 !important; }
[data-testid="stTextInput"] input, [data-testid="stTextArea"] textarea{ border-radius:10px !important; }
</style>
"""


# --------------------------------------------------------------------------- helpers
def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def pill(text: str, kind: str) -> str:
    return f'<span class="pill {kind}">{esc(text)}</span>'


def fmt_ts(ts) -> str:
    try:
        dt = datetime.fromtimestamp(float(ts))
    except (TypeError, ValueError, OSError):
        return ""
    t = dt.strftime("%I:%M %p").lstrip("0")
    if dt.date() == date.today():
        return f"Today, {t}"
    return f"{dt.strftime('%b')} {dt.day}, {t}"


def stat_card(icon: str, num, label: str, tone: str) -> str:
    return (
        f'<div class="stat {tone}"><div class="stat-ico">{ICON[icon]}</div>'
        f'<div><div class="stat-num">{esc(num)}</div><div class="stat-lbl">{esc(label)}</div></div></div>'
    )


def page_head(title: str, sub: str) -> str:
    return f'<div class="page-head"><div class="page-title">{esc(title)}</div><div class="page-sub">{esc(sub)}</div></div>'


def initials(name: str) -> str:
    if name.strip().lower() == "aashi":
        return "AT"
    parts = [p for p in name.split() if p]
    return "".join(p[0] for p in parts[:2]).upper() or "SD"


def go(page: str) -> None:
    st.session_state["page"] = page


def clear_result() -> None:
    st.session_state.pop("last_result", None)


# --------------------------------------------------------------------------- data
now = datetime.now()
today = date.today()
events = audit.read_all(cfg.audit_path)
pending_rows = store.pending()
pending_count = len(pending_rows)
sessions_pending = len({r["session"] for r in pending_rows})
recent_all = store.recent(500)

alerts_list = [e for e in events if e.get("event") in ("blocked", "edit_rejected", "failed")]
alerts_today = sum(
    1 for e in alerts_list if datetime.fromtimestamp(e.get("ts", 0)).date() == today
)
actions_today = sum(
    1 for r in recent_all
    if r["status"] == "EXECUTED" and r.get("executed_ts")
    and datetime.fromtimestamp(r["executed_ts"]).date() == today
)


def current_task_info() -> dict | None:
    task_rec = next((e for e in reversed(events) if e.get("event") == "task"), None)
    if not task_rec:
        return None
    sid = task_rec.get("session")
    sess_events = [e for e in events if e.get("session") == sid]
    actions = {a["id"]: a for a in store.for_session(sid)}
    pending_by_tool = Counter(a["tool"] for a in actions.values() if a["status"] == "PENDING")
    items: list[tuple[str, str, str]] = []
    for e in sess_events:
        ev = e.get("event")
        tool = e.get("tool", "")
        if ev == "proposed":
            if e.get("decision") != "ALLOW":
                items.append((WRITE_LABEL.get(tool) or READ_LABEL.get(tool) or tool,
                              f"Blocked: {e.get('reason', 'policy rule')}", "blocked"))
            elif tool in READ_TOOLS:
                items.append((READ_LABEL.get(tool, tool), "Completed", "done"))
        elif ev == "edit_rejected":
            items.append((WRITE_LABEL.get(tool, tool), f"Edit rejected: {e.get('reason', '')}", "blocked"))
        elif ev == "queued":
            a = actions.get(e.get("action_id")) or store.get(e.get("action_id"))
            if not a:
                continue
            status = a["status"]
            label = WRITE_LABEL.get(tool, tool)
            if status == "PENDING":
                n = pending_by_tool.get(tool, 1)
                items.append((label, f"{n} pending", "todo"))
            elif status == "EXECUTED":
                items.append((label, "Completed", "done"))
            elif status == "APPROVED":
                items.append((label, "Approved", "done"))
            elif status == "REJECTED":
                items.append((label, "Rejected", "skip"))
            else:
                items.append((label, "Failed", "blocked"))
    return {"task": task_rec.get("task", ""), "items": items, "ts": task_rec.get("ts", 0)}


def action_text(tool: str, args: dict) -> str:
    args = args or {}
    if tool in ("draft_email", "send_email"):
        return f"{WRITE_LABEL.get(tool, tool)}: {args.get('subject', '')}"
    if tool == "create_calendar_slot":
        return f"Create Calendar: {args.get('title', '')}"
    return tool


def activity_rows(limit: int = 6) -> list[dict]:
    rows: list[dict] = []
    for a in recent_all[:30]:
        label, kind = STATUS_MAP.get(a["status"], (a["status"], "gray"))
        rows.append({"ts": a["ts"], "text": action_text(a["tool"], a["args"]), "status": label, "kind": kind})
    for e in events:
        if e.get("event") == "proposed" and e.get("decision") == "ALLOW" and e.get("tool") in READ_TOOLS:
            args = e.get("args") or {}
            if e.get("tool") == "read_sheet":
                text = f"Read Sheet: {args.get('sheet_id') or args.get('spreadsheet_id') or 'sheet'}"
            else:
                text = "Check Calendar: Free/Busy"
            rows.append({"ts": e.get("ts", 0), "text": text, "status": "Completed", "kind": "green"})
    rows.sort(key=lambda r: r.get("ts", 0), reverse=True)
    return rows[:limit]


def checklist_html(items: list[tuple[str, str, str]]) -> str:
    parts = []
    for text, detail, state in items:
        if state == "done":
            ico = '<span class="ck done">✓</span>'
        elif state == "blocked":
            ico = '<span class="ck fail">!</span>'
        else:
            ico = '<span class="ck todo"></span>'
        parts.append(
            f'<div class="ck-row">{ico}<div><div class="ck-title">{esc(text)}</div>'
            f'<div class="ck-detail">{esc(detail)}</div></div></div>'
        )
    return "".join(parts)


# --------------------------------------------------------------------------- sidebar
page = st.session_state.get("page", "workspace")
if page not in PAGES:
    page = "workspace"

with st.sidebar:
    st.markdown(
        f'<div class="brand"><div>{ICON["shield"]}</div><div>'
        '<div class="brand-name">SafeDesk</div>'
        '<div class="brand-sub">A Human-Approved Workspace Agent</div></div></div>',
        unsafe_allow_html=True,
    )
    for key, label, icon in NAV:
        st.button(
            label, key=f"nav_{key}", icon=f":material/{icon}:", width="stretch",
            type="primary" if page == key else "secondary", on_click=go, args=(key,),
        )
    with st.container(key="nav_footer"):
        st.button(
            "Settings", key="nav_settings", icon=":material/settings:", width="stretch",
            type="primary" if page == "settings" else "secondary", on_click=go, args=("settings",),
        )
        st.button(
            "Help & Docs", key="nav_help", icon=":material/help:", width="stretch",
            type="primary" if page == "help" else "secondary", on_click=go, args=("help",),
        )

badge_css = ""
if pending_count:
    badge_css += (
        f'.st-key-nav_approvals button::after{{content:"{pending_count}";'
        'background:#dff1e5;color:#1c7a4c;}}'
    )
if alerts_today:
    badge_css += (
        f'.st-key-nav_security button::after{{content:"{alerts_today}";'
        'background:#fde3e1;color:#b3261e;}}'
    )
st.markdown("<style>" + CSS.split("<style>", 1)[1].rsplit("</style>", 1)[0] + badge_css + "</style>",
            unsafe_allow_html=True)

# flash message from the last approve / reject
flash = st.session_state.pop("flash", None)
if flash:
    kind, text = flash
    (st.success if kind == "success" else st.error)(text)


# --------------------------------------------------------------------------- pages
def page_workspace() -> None:
    period = "morning" if now.hour < 12 else ("afternoon" if now.hour < 17 else "evening")
    mode_html = (
        f'<span class="mode-pill">{ICON["flask"]} Demo Mode</span>' if mock
        else '<span class="mode-pill real">● Real Mode</span>'
    )
    st.markdown(
        '<div class="topbar"><div>'
        f'<h1 class="greet">Good {period}, {esc(user_name)} 👋</h1>'
        '<p class="greet-sub">Your workspace agent for safe and human-approved actions.</p></div>'
        '<div class="top-right">' + mode_html
        + f'<span class="icon-btn">{ICON["bell"]}</span>'
        f'<span class="avatar">{esc(initials(user_name))}</span></div></div>',
        unsafe_allow_html=True,
    )

    task_word = "Task" if sessions_pending <= 1 else "Tasks"
    cols = st.columns(4)
    stats = [
        ("play", sessions_pending, f"{task_word} in Progress", "green"),
        ("clock", pending_count, "Pending Approvals", "amber"),
        ("alert", alerts_today, "Security Alert", "red"),
        ("check", actions_today, "Actions (Today)", "green"),
    ]
    for col, (ic, num, lbl, tone) in zip(cols, stats):
        col.markdown(stat_card(ic, num, lbl, tone), unsafe_allow_html=True)

    st.write("")

    info = current_task_info()
    with st.container(key="card_task"):
        left, right = st.columns([3, 2], gap="large")
        with left:
            if not info:
                badge = pill("Ready", "gray")
            elif pending_count:
                badge = pill("In Progress", "green")
            else:
                badge = pill("Completed", "green")
            st.markdown(
                f'<div class="card-head"><span class="card-title">Current Task</span>{badge}</div>',
                unsafe_allow_html=True,
            )
            if info:
                st.markdown(
                    f'<div class="task-text">{esc(info["task"])}</div>' + checklist_html(info["items"]),
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    '<div class="empty">No task yet. Type a task in New Task below and press Go.</div>',
                    unsafe_allow_html=True,
                )
        with right:
            with st.container(key="next_box"):
                st.markdown('<div class="na-title">Next Action</div>', unsafe_allow_html=True)
                na = ("Review and approve pending actions." if pending_count
                      else "No actions wait for you. Start a new task below.")
                st.markdown(f'<div class="na-text">{esc(na)}</div>', unsafe_allow_html=True)
                st.button("Open Approval Queue →", key="next_action", type="primary", width="stretch",
                          on_click=go, args=("approvals",))

    st.write("")

    with st.container(key="card_recent"):
        h1, h2 = st.columns([5, 1], vertical_alignment="center")
        h1.markdown('<div class="card-title">Recent Activity</div>', unsafe_allow_html=True)
        h2.button("View All", key="view_all", width="stretch", on_click=go, args=("audit",))
        rows = activity_rows(6)
        if rows:
            body = "".join(
                f'<div class="act-row"><span class="act-time">{esc(fmt_ts(r["ts"]))}</span>'
                f'<span class="act-name">{esc(r["text"])}</span>{pill(r["status"], r["kind"])}</div>'
                for r in rows
            )
            st.markdown(body, unsafe_allow_html=True)
        else:
            st.markdown('<div class="empty">No activity yet. Start a task below.</div>', unsafe_allow_html=True)

    st.write("")

    with st.container(key="card_new"):
        st.markdown('<div class="card-title">New Task</div>', unsafe_allow_html=True)
        with st.form("task_form", clear_on_submit=True, border=False):
            c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
            task = c1.text_input(
                "Your task",
                placeholder="Example: Draft reminder emails to vendors with overdue invoices.",
                label_visibility="collapsed",
            )
            submitted = c2.form_submit_button("Go", type="primary", width="stretch")
        if submitted:
            if not task.strip():
                st.warning("Type a task first.")
            else:
                ctx = new_session(cfg, store=store, mock=mock)
                with st.spinner("Working on your task..."):
                    try:
                        result = run_agent(task.strip(), ctx)
                    except Exception as e:
                        result = f"Could not run: {type(e).__name__}: {e}"
                st.session_state["last_result"] = result
                st.rerun()

    last_result = st.session_state.get("last_result")
    if last_result:
        with st.container(key="card_result"):
            st.markdown('<div class="card-title">Result</div>', unsafe_allow_html=True)
            st.markdown(last_result)
            st.button("Clear", key="clear-result", on_click=clear_result)


def page_approvals() -> None:
    st.markdown(page_head("Approval Queue",
                          "Check each action. Nothing runs until you press Approve."),
                unsafe_allow_html=True)
    rows = store.pending()
    if not rows:
        st.markdown('<div class="empty-card">Nothing needs approval right now. Type a task on the '
                    'Workspace page and press Go.</div>', unsafe_allow_html=True)
        return

    ctx = new_session(cfg, store=store, mock=mock)
    for row in rows:
        aid = row["id"]
        tool = row["tool"]
        a = row["args"]
        with st.container(key="card_act"):
            st.markdown(f'<div class="card-title">{esc(ACTION_TITLE.get(tool, tool))}</div>',
                        unsafe_allow_html=True)
            if row["tainted"]:
                st.warning("⚠ This was drafted after reading sheet data. Check it carefully.")

            if tool in ("draft_email", "send_email"):
                st.markdown(f"**To:** {', '.join(a['to'])}")
                st.markdown(f"**Subject:** {a['subject']}")
                st.markdown("**Message:**")
                st.text(a["body"])
            else:
                st.markdown(f"**Title:** {a['title']}")
                st.markdown(f"**Start:** {a['start']}")
                st.markdown(f"**End:** {a['end']}")
                if a.get("description"):
                    st.markdown(f"**Description:** {a['description']}")

            edited = dict(a)
            with st.expander("Edit before approving"):
                if tool in ("draft_email", "send_email"):
                    edited["to"] = [x.strip() for x in st.text_input(
                        "To (comma separated)", value=", ".join(a["to"]), key=f"to-{aid}").split(",") if x.strip()]
                    edited["subject"] = st.text_input("Subject", value=a["subject"], key=f"subj-{aid}")
                    edited["body"] = st.text_area("Message", value=a["body"], height=170, key=f"body-{aid}")
                    for span in copied_spans(edited["body"], ctx.untrusted):
                        st.warning(f"Text copied from sheet data: {span}")
                else:
                    edited["title"] = st.text_input("Title", value=a["title"], key=f"title-{aid}")
                    edited["start"] = st.text_input("Start", value=a["start"], key=f"start-{aid}")
                    edited["end"] = st.text_input("End", value=a["end"], key=f"end-{aid}")
                    edited["description"] = st.text_area("Description", value=a.get("description", ""), key=f"desc-{aid}")

            confirm = ""
            if tool == "send_email":
                confirm = st.text_input("This will send the email. Type SEND to confirm.", key=f"confirm-{aid}")

            edited_args = None if edited == a else edited
            b1, b2, _ = st.columns([1, 1, 3])
            if b1.button("Approve", key=f"approve-{aid}", type="primary"):
                try:
                    store.approve(aid, human=human, edited_args=edited_args, confirm=confirm, cfg=cfg)
                    result = store.execute(aid, ctx, cfg=cfg)
                    if tool == "send_email":
                        msg = f"Approved. Email sent to {', '.join(result.get('to', []))}."
                    elif tool == "draft_email":
                        msg = f"Approved. Draft created for {', '.join(result.get('to', []))}."
                    else:
                        msg = f"Approved. Event added: {result.get('title', a.get('title', ''))}."
                    st.session_state["flash"] = ("success", msg)
                    st.rerun()
                except Exception as e:
                    st.error(f"Not done: {e}")
            if b2.button("Reject", key=f"reject-{aid}"):
                try:
                    store.reject(aid, human=human, reason="rejected in dashboard", cfg=cfg)
                    st.session_state["flash"] = ("success", "Rejected. Nothing was done.")
                    st.rerun()
                except Exception as e:
                    st.error(f"Not done: {e}")
        st.write("")


def page_security() -> None:
    st.markdown(page_head("Security Alerts",
                          "Blocked actions, rejected edits and failed runs. SafeDesk stops these for you."),
                unsafe_allow_html=True)
    if not alerts_list:
        st.markdown('<div class="empty-card">No security alerts. SafeDesk did not block anything yet.</div>',
                    unsafe_allow_html=True)
        return
    kind_map = {"blocked": ("Blocked", "red"), "edit_rejected": ("Edit rejected", "amber"),
                "failed": ("Failed", "red")}
    rows_html = []
    for e in sorted(alerts_list, key=lambda x: x.get("ts", 0), reverse=True)[:100]:
        label, kind = kind_map.get(e.get("event", ""), (e.get("event", ""), "gray"))
        detail = e.get("reason") or e.get("error") or ""
        rows_html.append(
            f'<tr><td class="muted">{esc(fmt_ts(e.get("ts")))}</td>'
            f'<td>{pill(label, kind)}</td><td>{esc(e.get("tool", ""))}</td>'
            f'<td>{esc(detail)}</td></tr>'
        )
    st.markdown(
        '<div class="empty-card"><table class="tbl"><thead><tr><th>Time</th><th>Alert</th>'
        '<th>Tool</th><th>Reason</th></tr></thead><tbody>' + "".join(rows_html) + "</tbody></table></div>",
        unsafe_allow_html=True,
    )


def event_detail(e: dict) -> str:
    for k in ("task", "reason", "decision", "action_id", "by", "error"):
        if e.get(k):
            label = {"action_id": "action", "by": "by", "task": "task"}.get(k, k)
            return f"{label}: {e[k]}"
    return ""


def page_audit() -> None:
    st.markdown(page_head("Audit Logs", "Every decision and action, newest first. The log is append-only."),
                unsafe_allow_html=True)
    if not events:
        st.markdown('<div class="empty-card">No audit events yet.</div>', unsafe_allow_html=True)
        return
    names = sorted({e.get("event", "") for e in events})
    choice = st.selectbox("Filter by event", ["All events"] + names, key="audit_filter")
    picked = events if choice == "All events" else [e for e in events if e.get("event") == choice]
    rows_html = []
    for e in sorted(picked, key=lambda x: x.get("ts", 0), reverse=True)[:150]:
        rows_html.append(
            f'<tr><td class="muted">{esc(fmt_ts(e.get("ts")))}</td>'
            f'<td>{pill(e.get("event", ""), "gray")}</td><td>{esc(e.get("tool", ""))}</td>'
            f'<td>{esc(event_detail(e))}</td></tr>'
        )
    st.markdown(
        '<div class="empty-card"><table class="tbl"><thead><tr><th>Time</th><th>Event</th>'
        '<th>Tool</th><th>Details</th></tr></thead><tbody>' + "".join(rows_html) + "</tbody></table></div>",
        unsafe_allow_html=True,
    )


def page_settings() -> None:
    st.markdown(page_head("Settings", "Choose which account SafeDesk uses for approved actions."),
                unsafe_allow_html=True)
    with st.container(key="card_new"):
        new_real = st.toggle(
            "Use real Google account",
            value=real,
            key="real_toggle",
            help="Off: demo mode. Actions are fake and stay on this computer. "
                 "On: actions use your Gmail and Calendar.",
        )
        st.caption("Demo mode keeps all actions fake. Real mode uses your Google account. "
                   "Nothing runs without your approval in both modes.")
        if not has_key:
            st.caption(f"No {api_key_env(cfg.provider)} found in .env. Real mode needs it.")
        st.caption(f"Planner: {cfg.provider} / {cfg.model}")
        st.caption(f"Queue database: `{cfg.db_path}`")
        st.caption(f"Audit log: `{cfg.audit_path}`")
    if new_real != real:
        st.session_state["real_mode"] = new_real
        st.rerun()

    st.write("")
    st.markdown(
        '<div class="empty-card">' + (pill("Demo Mode", "green") if mock else pill("Real Mode", "green"))
        + '<div style="margin-top:.5rem">'
        + ("Actions are fake. Your Gmail and Calendar are not touched." if mock
           else "Approved actions use your Gmail and Calendar.")
        + "</div></div>",
        unsafe_allow_html=True,
    )


def page_help() -> None:
    st.markdown(page_head("Help & Docs", "Short guide to SafeDesk."), unsafe_allow_html=True)
    st.markdown(
        '<div class="empty-card">'
        '<div class="card-title" style="margin-bottom:.4rem">How it works</div>'
        '<p style="margin-bottom:.7rem">1. Type a task on the Workspace page and press Go.</p>'
        '<p style="margin-bottom:.7rem">2. SafeDesk reads data and prepares actions. Write actions wait in the Approval Queue.</p>'
        '<p style="margin-bottom:.7rem">3. Open Approval Queue. Check each action. Press Approve or Reject. For email send, type SEND.</p>'
        '<p style="margin-bottom:1rem">4. See every event in Audit Logs. See blocked actions in Security Alerts.</p>'
        '<div class="card-title" style="margin-bottom:.4rem">Safety rules</div>'
        '<p style="margin-bottom:.7rem">Nothing runs without your approval. The approval is tied to the exact action. '
        'Sheet text never gives orders to SafeDesk. Policy checks block unsafe actions.</p>'
        '<div class="card-title" style="margin-bottom:.4rem">More reading</div>'
        '<p>See <b>README.md</b> for setup and <b>THREAT_MODEL.md</b> for the safety design. '
        'Turn on real mode in Settings to use your Google account.</p>'
        "</div>",
        unsafe_allow_html=True,
    )


RENDER = {
    "workspace": page_workspace,
    "approvals": page_approvals,
    "security": page_security,
    "audit": page_audit,
    "settings": page_settings,
    "help": page_help,
}
RENDER[page]()
