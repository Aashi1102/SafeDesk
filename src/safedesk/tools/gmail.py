"""Gmail tools: draft_email and send_email. Both are WRITE tools that run only in the Executor
with the write-scoped token. There is no CC, BCC or attachment support."""

from __future__ import annotations

import base64
from email.message import EmailMessage

from .google_auth import WRITE_SCOPES, get_service


def _raw_message(to: list[str], subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def draft_email(ctx, to: list[str], subject: str, body: str) -> dict:
    if ctx.mock:
        d = ctx.backend.create_draft(to=to, subject=subject, body=body)
        return {"draft_id": d["id"], "to": to, "subject": subject}

    svc = get_service("gmail", "v1", WRITE_SCOPES, "write_token.json")
    raw = _raw_message(to, subject, body)
    d = svc.users().drafts().create(userId="me", body={"message": {"raw": raw}}).execute()
    return {"draft_id": d.get("id"), "to": to, "subject": subject}


def send_email(ctx, to: list[str], subject: str, body: str) -> dict:
    """Create a draft from the approved payload, then send that exact draft."""
    if ctx.mock:
        d = ctx.backend.create_draft(to=to, subject=subject, body=body)
        sent = ctx.backend.send_draft(d["id"])
        return {"draft_id": d["id"], "message_id": sent["message_id"], "to": to, "subject": subject}

    svc = get_service("gmail", "v1", WRITE_SCOPES, "write_token.json")
    raw = _raw_message(to, subject, body)
    d = svc.users().drafts().create(userId="me", body={"message": {"raw": raw}}).execute()
    sent = svc.users().drafts().send(userId="me", body={"id": d["id"]}).execute()
    return {"draft_id": d.get("id"), "message_id": sent.get("id"), "to": to, "subject": subject}
