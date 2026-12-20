"""Deterministic policy engine. Pure Python, no LLM inside.

Every proposed tool call passes through check(). A call is allowed only if it
passes schema validation, limits, allowlists and taint rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from pydantic import ValidationError

from .config import Config, EmailPolicy
from .sanitize import clean_obj
from .schemas import SCHEMAS

URL_RE = re.compile(
    r"(?i)(?:\b(?:https?|ftp|file)://|\bwww\.|\[[^\]]*\]\([^)]*\)|<img\b|\bdata:\S|"
    r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/\S*)"
)
_ADDR_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._%+\-]*[a-z0-9])?@([a-z0-9](?:[a-z0-9\-]*[a-z0-9])?\.)+[a-z]{2,}$")


@dataclass
class Decision:
    allowed: bool
    reason: str = ""


class PolicyViolation(Exception):
    """Raised when a human edit fails re-validation."""


def is_allowlisted(addr: Any, email: EmailPolicy) -> bool:
    """Exact-match allowlist. No fuzzy matching, no punycode, no mixed-script domains."""
    if not isinstance(addr, str):
        return False
    a = addr.strip().lower()
    if not a or not a.isascii() or any(c.isspace() for c in a):
        return False
    m = _ADDR_RE.match(a)
    if not m:
        return False
    domain = a.split("@", 1)[1]
    if "xn--" in domain:  # punycode / homograph domain
        return False
    if a in email.allowed_addresses:
        return True
    return domain in email.allowed_domains


def _parse_hours(spec: str) -> tuple[time, time]:
    start_s, end_s = spec.split("-")
    return time.fromisoformat(start_s.strip()), time.fromisoformat(end_s.strip())


def _aware_pair(a: datetime, b: datetime) -> tuple[datetime, datetime]:
    """Make both datetimes naive so comparisons work (uses the local wall clock)."""
    return a.replace(tzinfo=None), b.replace(tzinfo=None)


def check_args(tool: str, args: dict, cfg: Config, tainted: bool, now: datetime | None = None,
               pending_count: int = 0, ignore_pending: bool = False,
               call_times: list[float] | None = None) -> tuple[Decision, Any]:
    """Validate one tool call. Returns (decision, cleaned_args_or_model)."""
    model = SCHEMAS.get(tool)
    if model is None:
        return Decision(False, f"unknown tool: {tool}"), None

    if not isinstance(args, dict):
        return Decision(False, "arguments must be an object"), None
    try:
        parsed = model(**args)
    except ValidationError as e:
        err = e.errors()[0]
        loc = ".".join(str(x) for x in err.get("loc", ())) or "args"
        return Decision(False, f"invalid arguments: {loc}: {err['msg']}"), None

    clean = clean_obj(parsed.model_dump(mode="json"))
    now = (now or datetime.now()).replace(tzinfo=None)

    if not ignore_pending and pending_count >= cfg.max_pending:
        return Decision(False, "too many pending actions"), clean

    if tool == "read_sheet":
        if clean["spreadsheet_id"] not in cfg.spreadsheets:
            return Decision(False, f"spreadsheet not allowlisted: {clean['spreadsheet_id']}"), clean
        return Decision(True), clean

    if tool == "check_free_busy":
        try:
            t0, t1 = _aware_pair(datetime.fromisoformat(clean["time_min"]), datetime.fromisoformat(clean["time_max"]))
        except ValueError:
            return Decision(False, "invalid datetime"), clean
        if t1 <= t0:
            return Decision(False, "time_max must be after time_min"), clean
        if t1 - t0 > timedelta(days=cfg.calendar.freebusy_max_window_days):
            return Decision(False, "free/busy window is longer than allowed"), clean
        if t0 < now - timedelta(minutes=1):
            return Decision(False, "free/busy window is in the past"), clean
        return Decision(True), clean

    if tool in ("draft_email", "send_email"):
        em = cfg.email
        to = clean["to"]
        if len(to) > em.max_recipients:
            return Decision(False, "too many recipients"), clean
        for r in to:
            if not is_allowlisted(r, em):
                return Decision(False, f"recipient not allowlisted: {r}"), clean
        if len(clean["subject"]) > em.max_subject_chars:
            return Decision(False, "subject too long"), clean
        if "\n" in clean["subject"] or "\r" in clean["subject"]:
            return Decision(False, "subject must be one line"), clean
        if not clean["subject"].strip():
            return Decision(False, "subject is empty"), clean
        if not clean["body"].strip():
            return Decision(False, "body is empty"), clean
        if len(clean["body"]) > em.max_body_chars:
            return Decision(False, "body too long"), clean
        if tainted and URL_RE.search(clean["body"] + "\n" + clean["subject"]):
            return Decision(False, "URLs blocked after reading untrusted data"), clean
        return Decision(True), clean

    if tool == "create_calendar_slot":
        cal = cfg.calendar
        try:
            start, end = _aware_pair(datetime.fromisoformat(clean["start"]), datetime.fromisoformat(clean["end"]))
        except ValueError:
            return Decision(False, "invalid datetime"), clean
        attendees = clean.get("attendees") or []
        if attendees:
            if not cal.send_invites:
                return Decision(False, "calendar invites to others are disabled"), clean
            if len(attendees) > cal.max_attendees:
                return Decision(False, "too many attendees"), clean
            for a in attendees:
                if not is_allowlisted(a, cfg.email):
                    return Decision(False, f"attendee not allowlisted: {a}"), clean
        if end <= start:
            return Decision(False, "end must be after start"), clean
        if (end - start) > timedelta(minutes=cal.max_duration_minutes):
            return Decision(False, "event is longer than allowed"), clean
        open_t, close_t = _parse_hours(cal.business_hours)
        if start.date() != end.date():
            return Decision(False, "event must start and end on the same day"), clean
        if start.time() < open_t or end.time() > close_t:
            return Decision(False, "outside allowed time window"), clean
        if start.date() < now.date():
            return Decision(False, "event is in the past"), clean
        if start.date() > (now + timedelta(days=cal.window_days_ahead)).date():
            return Decision(False, "event is too far in the future"), clean
        return Decision(True), clean

    return Decision(False, f"unknown tool: {tool}"), clean


def check(tool: str, args: dict, ctx: Any) -> Decision:
    """Check a proposed call against policy in the context of a Session."""
    pending = ctx.store.pending_count(ctx.id) if getattr(ctx, "store", None) is not None else 0
    now = ctx.now() if hasattr(ctx, "now") else datetime.now()
    recent = [t for t in getattr(ctx, "call_times", []) if t > now.timestamp() - 60]
    if len(recent) >= ctx.cfg.max_calls_per_minute:
        return Decision(False, "rate limit: too many calls per minute")
    decision, _ = check_args(tool, args, ctx.cfg, bool(ctx.tainted), now=now,
                             pending_count=pending, call_times=recent)
    ctx.call_times = recent
    return decision
