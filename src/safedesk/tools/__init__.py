"""Tool registry. This is the full, closed set of tools that exist in SafeDesk."""

from __future__ import annotations

from . import calendar, gmail, sheets

# Read-only tools: run immediately with the read-only token, and taint the session.
READ_TOOLS = {
    "read_sheet": sheets.read_sheet,
    "check_free_busy": calendar.check_free_busy,
}

# Write tools: run only in the Executor after human approval (write-scoped token).
EXECUTORS = {
    "draft_email": gmail.draft_email,
    "send_email": gmail.send_email,
    "create_calendar_slot": calendar.create_calendar_slot,
}

__all__ = ["READ_TOOLS", "EXECUTORS"]
