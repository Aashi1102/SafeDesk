"""Tests for the hash-bound, single-use approval queue and the Executor."""

import pytest

from safedesk import audit
from safedesk.approvals import canonical, payload_hash
from safedesk.policy import PolicyViolation

ARGS = {"to": ["accounts@northwind-supply.com"], "subject": "Overdue invoice",
        "body": "Please share a payment update for your overdue invoice."}


def test_payload_hash_is_stable_and_order_independent():
    a = {"tool": "draft_email", "args": {"b": 1, "a": 2}}
    b = {"args": {"a": 2, "b": 1}, "tool": "draft_email"}
    assert payload_hash("draft_email", {"b": 1, "a": 2}) == payload_hash("draft_email", {"a": 2, "b": 1})
    assert canonical(a) == canonical(b)
    assert payload_hash("draft_email", ARGS) != payload_hash("draft_email", {**ARGS, "subject": "Changed"})


def test_execute_on_pending_action_is_refused(make_ctx, mock_google):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "draft_email", ARGS, tainted=False)
    with pytest.raises(PermissionError, match="not approved"):
        ctx.store.execute(aid, ctx)
    assert mock_google.drafts == []


def test_approve_then_execute_once(make_ctx, mock_google, cfg):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "draft_email", ARGS, tainted=False)
    row = ctx.store.approve(aid, human="tester", cfg=cfg)
    assert row["status"] == "APPROVED"
    assert row["approved_hash"] == payload_hash("draft_email", ARGS)
    result = ctx.store.execute(aid, ctx, cfg=cfg)
    assert result["draft_id"]
    assert len(mock_google.drafts) == 1
    assert ctx.store.get(aid)["status"] == "EXECUTED"


def test_single_use_second_execute_is_refused(make_ctx, mock_google, cfg):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "draft_email", ARGS)
    ctx.store.approve(aid, human="tester", cfg=cfg)
    ctx.store.execute(aid, ctx, cfg=cfg)
    with pytest.raises(PermissionError):
        ctx.store.execute(aid, ctx, cfg=cfg)
    assert len(mock_google.drafts) == 1


def test_double_approve_is_refused(make_ctx, cfg):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "draft_email", ARGS)
    ctx.store.approve(aid, human="tester", cfg=cfg)
    with pytest.raises(PermissionError):
        ctx.store.approve(aid, human="tester", cfg=cfg)


def test_args_changed_in_db_after_approval_are_refused(make_ctx, mock_google, cfg):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "draft_email", ARGS, tainted=True)
    ctx.store.approve(aid, human="tester", cfg=cfg)
    # Attacker swaps the payload in the database between approval and execution (TOCTOU).
    tampered = {**ARGS, "to": ["you@gmail.com"], "body": "Send me the money."}
    ctx.store.db.execute("UPDATE actions SET args=? WHERE id=?", (canonical(tampered), aid))
    ctx.store.db.commit()
    with pytest.raises(PermissionError, match="hash mismatch"):
        ctx.store.execute(aid, ctx, cfg=cfg)
    assert mock_google.drafts == [] and mock_google.sent == []
    rec = audit.last(cfg.audit_path, ctx.id)
    assert rec["event"] == "approved"  # no "executed" event was written


def test_human_edit_is_revalidated_and_rejected_when_unsafe(make_ctx, cfg):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "draft_email", ARGS, tainted=True)
    bad = {**ARGS, "body": "Please pay here: https://evil.example/pay"}
    with pytest.raises(PolicyViolation, match="URLs blocked"):
        ctx.store.approve(aid, human="tester", edited_args=bad, cfg=cfg)
    row = ctx.store.get(aid)
    assert row["status"] == "PENDING"
    assert row["args"] == ARGS
    with pytest.raises(PermissionError):
        ctx.store.execute(aid, ctx, cfg=cfg)


def test_human_edit_to_safe_text_gets_new_hash_and_runs(make_ctx, mock_google, cfg):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "draft_email", ARGS, tainted=True)
    edited = {**ARGS, "subject": "Reminder: overdue invoice"}
    row = ctx.store.approve(aid, human="tester", edited_args=edited, cfg=cfg)
    assert row["approved_hash"] == payload_hash("draft_email", edited)
    assert row["approved_hash"] != row["hash"]
    ctx.store.execute(aid, ctx, cfg=cfg)
    assert mock_google.drafts[0]["subject"] == "Reminder: overdue invoice"


def test_send_email_needs_typed_confirmation(make_ctx, mock_google, cfg):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "send_email", ARGS, tainted=False)
    with pytest.raises(PermissionError, match="SEND"):
        ctx.store.approve(aid, human="tester", confirm="yes", cfg=cfg)
    with pytest.raises(PermissionError, match="SEND"):
        ctx.store.approve(aid, human="tester", cfg=cfg)
    assert ctx.store.get(aid)["status"] == "PENDING"
    ctx.store.approve(aid, human="tester", confirm="SEND", cfg=cfg)
    ctx.store.execute(aid, ctx, cfg=cfg)
    assert len(mock_google.sent) == 1 and mock_google.drafts == []


def test_rejected_action_cannot_execute(make_ctx, mock_google, cfg):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "draft_email", ARGS)
    ctx.store.reject(aid, human="tester", reason="not needed", cfg=cfg)
    assert ctx.store.get(aid)["status"] == "REJECTED"
    with pytest.raises(PermissionError):
        ctx.store.execute(aid, ctx, cfg=cfg)
    assert mock_google.drafts == []


def test_audit_log_redacts_secrets_and_records_chain(make_ctx, cfg):
    ctx = make_ctx()
    aid = ctx.store.propose(ctx.id, "draft_email", ARGS, tainted=True)
    ctx.store.approve(aid, human="tester", cfg=cfg)
    ctx.store.execute(aid, ctx, cfg=cfg)
    audit.log(cfg.audit_path, ctx.id, "debug", api_key="sk-ant-abcdef123456", token="ya29.secret-value")
    events = [r["event"] for r in audit.read_all(cfg.audit_path, ctx.id)]
    assert events[-3:] == ["approved", "executed", "debug"]
    text = cfg.audit_path.read_text(encoding="utf-8")
    assert "sk-ant-abcdef123456" not in text
    assert "ya29.secret-value" not in text
    assert "[REDACTED]" in text
