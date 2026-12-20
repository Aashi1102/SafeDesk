"""Calendar tools. check_free_busy is READ (read-only token); create_calendar_slot is WRITE (executor token)."""

from __future__ import annotations

import json

from .google_auth import READ_SCOPES, WRITE_SCOPES, get_service


def check_free_busy(ctx, time_min, time_max) -> str:
    t0 = time_min if isinstance(time_min, str) else time_min.isoformat()
    t1 = time_max if isinstance(time_max, str) else time_max.isoformat()
    if ctx.mock:
        return ctx.backend.check_free_busy(time_min=t0, time_max=t1)

    svc = get_service("calendar", "v3", READ_SCOPES, "read_token.json")
    resp = svc.freebusy().query(body={
        "timeMin": t0,
        "timeMax": t1,
        "items": [{"id": "primary"}],
    }).execute()
    busy = resp.get("calendars", {}).get("primary", {}).get("busy", [])
    return json.dumps({"calendar": "primary", "time_min": t0, "time_max": t1, "busy": busy})


def create_calendar_slot(ctx, title: str, start, end, description: str = "", attendees: list[str] | None = None) -> dict:
    s = start if isinstance(start, str) else start.isoformat()
    e = end if isinstance(end, str) else end.isoformat()
    attendees = attendees or []
    if ctx.mock:
        return ctx.backend.create_event(title=title, start=s, end=e, description=description, attendees=attendees)

    svc = get_service("calendar", "v3", WRITE_SCOPES, "write_token.json")
    # sendUpdates="none": no invites or notifications go to anyone.
    body = {
        "summary": title,
        "description": description,
        "start": {"dateTime": s},
        "end": {"dateTime": e},
    }
    if attendees:
        body["attendees"] = [{"email": a} for a in attendees]
    ev = svc.events().insert(calendarId="primary", body=body, sendUpdates="none").execute()
    return {"id": ev.get("id"), "htmlLink": ev.get("htmlLink"), "title": title, "start": s, "end": e}
