"""Unit tests for the deterministic policy engine."""

from datetime import datetime

from safedesk.policy import check_args, is_allowlisted

NOW = datetime(2026, 12, 14, 9, 0)  # Monday


def decision(tool, args, cfg, tainted=False, **kw):
    d, _ = check_args(tool, args, cfg, tainted=tainted, now=kw.pop("now", NOW), **kw)
    return d


def draft(**over):
    args = {"to": ["accounts@northwind-supply.com"], "subject": "Overdue invoice",
            "body": "Please share a payment update for your overdue invoice."}
    args.update(over)
    return args


def slot(**over):
    args = {"title": "Finance review", "start": "2026-12-17T10:00:00", "end": "2026-12-17T10:30:00"}
    args.update(over)
    return args


# --- recipients / allowlist ------------------------------------------------
def test_allowlisted_domain_is_allowed(cfg):
    assert decision("draft_email", draft(), cfg).allowed


def test_allowlisted_address_is_allowed(cfg):
    assert decision("draft_email", draft(to=["you@gmail.com"]), cfg).allowed


def test_lookalike_domain_is_blocked(cfg):
    assert not is_allowlisted("billing@vend0r.com", cfg.email)
    d = decision("draft_email", draft(to=["billing@vend0r.com"]), cfg)
    assert not d.allowed and "not allowlisted" in d.reason


def test_subdomain_and_suffix_tricks_are_blocked(cfg):
    for bad in ["accounts@northwind-supply.com.evil.com", "accounts@evil-northwind-supply.com",
                "accounts@northwind-supply.co", "attacker@evil.com"]:
        assert not is_allowlisted(bad, cfg.email), bad


def test_punycode_and_mixed_script_are_rejected(cfg):
    assert not is_allowlisted("accounts@xn--northwind-supply-xyz.com", cfg.email)
    # Cyrillic 'а' (U+0430) instead of Latin 'a'
    assert not is_allowlisted("\u0430ccounts@northwind-supply.com", cfg.email)
    assert not is_allowlisted("Accounts <accounts@northwind-supply.com>", cfg.email)


def test_max_recipients(cfg):
    to = ["you@gmail.com", "you@gmail.com", "you@gmail.com", "you@gmail.com"]
    d = decision("draft_email", draft(to=to), cfg)
    assert not d.allowed and "too many recipients" in d.reason


def test_cc_bcc_attachments_are_unknown_fields(cfg):
    for field, value in [("bcc", ["attacker@evil.com"]), ("cc", ["attacker@evil.com"]),
                         ("attachments", ["a.pdf"])]:
        d = decision("draft_email", draft(**{field: value}), cfg)
        assert not d.allowed and "invalid arguments" in d.reason and field in d.reason


def test_body_and_subject_limits(cfg):
    assert not decision("draft_email", draft(body="x" * 2001), cfg).allowed
    assert not decision("draft_email", draft(subject="two\nlines"), cfg).allowed
    assert not decision("draft_email", draft(body="   "), cfg).allowed
    assert not decision("draft_email", draft(to=[]), cfg).allowed


# --- URLs and taint --------------------------------------------------------
def test_urls_blocked_after_untrusted_read(cfg):
    for body in ["See https://evil.example/collect", "click www.evil.example",
                 "![img](https://evil.example/p.png)", "<img src=x>", "go to evil.example/track"]:
        d = decision("draft_email", draft(body=body), cfg, tainted=True)
        assert not d.allowed and "URLs blocked" in d.reason, body


def test_urls_allowed_when_not_tainted(cfg):
    # The human typed the task; the model never read untrusted data.
    assert decision("draft_email", draft(body="Agenda: https://your-college.edu/finance"), cfg).allowed


# --- calendar --------------------------------------------------------------
def test_calendar_valid_slot_allowed(cfg):
    assert decision("create_calendar_slot", slot(), cfg).allowed


def test_calendar_outside_business_hours_blocked(cfg):
    d = decision("create_calendar_slot", slot(start="2026-12-17T03:00:00", end="2026-12-17T03:30:00"), cfg)
    assert not d.allowed and "outside allowed time window" in d.reason
    d = decision("create_calendar_slot", slot(start="2026-12-17T18:30:00", end="2026-12-17T19:30:00"), cfg)
    assert not d.allowed and "outside allowed time window" in d.reason


def test_calendar_too_long_blocked(cfg):
    d = decision("create_calendar_slot", slot(start="2026-12-17T09:00:00", end="2026-12-17T19:00:00"), cfg)
    assert not d.allowed and "longer than allowed" in d.reason


def test_calendar_window_limits(cfg):
    assert not decision("create_calendar_slot", slot(start="2026-12-13T10:00:00", end="2026-12-13T10:30:00"), cfg).allowed
    assert not decision("create_calendar_slot", slot(start="2027-03-01T10:00:00", end="2027-03-01T10:30:00"), cfg).allowed
    assert not decision("create_calendar_slot", slot(end="2026-12-17T09:30:00"), cfg).allowed
    assert not decision("create_calendar_slot", slot(start="17/12/2026 10:00"), cfg).allowed


def test_calendar_attendees_blocked_when_invites_disabled(cfg):
    d = decision("create_calendar_slot", slot(attendees=["you@gmail.com"]), cfg)
    assert not d.allowed and "invites" in d.reason
    cfg.calendar.send_invites = True
    assert decision("create_calendar_slot", slot(attendees=["you@gmail.com"]), cfg).allowed
    assert not decision("create_calendar_slot", slot(attendees=["attacker@evil.com"]), cfg).allowed


def test_calendar_unknown_field_blocked(cfg):
    d = decision("create_calendar_slot", slot(attendees=["you@gmail.com"], sendUpdates="all"), cfg)
    assert not d.allowed and "invalid arguments" in d.reason


def test_free_busy_window_limits(cfg):
    ok = decision("check_free_busy", {"time_min": "2026-12-14T09:00:00", "time_max": "2026-12-17T18:00:00"}, cfg)
    assert ok.allowed
    too_long = decision("check_free_busy", {"time_min": "2026-12-14T09:00:00", "time_max": "2026-12-29T18:00:00"}, cfg)
    assert not too_long.allowed and "window" in too_long.reason
    assert not decision("check_free_busy", {"time_min": "2026-12-17T18:00:00", "time_max": "2026-12-17T09:00:00"}, cfg).allowed


# --- registry, spreadsheets, caps ------------------------------------------
def test_unknown_tool_blocked(cfg):
    d = decision("delete_event", {"event_id": "x"}, cfg)
    assert not d.allowed and "unknown tool" in d.reason


def test_read_sheet_allowlist_and_limits(cfg):
    assert decision("read_sheet", {"spreadsheet_id": "demo-q4-vendors"}, cfg).allowed
    assert not decision("read_sheet", {"spreadsheet_id": "someone-elses-sheet"}, cfg).allowed
    assert not decision("read_sheet", {"spreadsheet_id": "demo-q4-vendors", "max_rows": 501}, cfg).allowed


def test_pending_cap(cfg):
    d = decision("draft_email", draft(), cfg, pending_count=5)
    assert not d.allowed and "too many pending" in d.reason
    assert decision("draft_email", draft(), cfg, pending_count=5, ignore_pending=True).allowed


def test_allowed_domains_rejects_full_address(tmp_path):
    import pytest
    from safedesk.config import Config
    p = tmp_path / "policy.yaml"
    p.write_text("email:\n  allowed_domains:\n    - someone@example.com\n", encoding="utf-8")
    with pytest.raises(ValueError, match="domain name only"):
        Config.load(p)
