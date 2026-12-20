"""Offline fake of Google Workspace with the same interface as the real tools."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

DEFAULT_SHEET_ID = "demo-q4-vendors"


class MockGoogle:
    """In-memory Sheets, Gmail and Calendar. Used by tests and by --mock demo mode."""

    def __init__(self, sheet_csv: str = "", sheet_id: str = DEFAULT_SHEET_ID, busy: list[str] | None = None):
        self.sheets: dict[str, str] = {sheet_id: sheet_csv}
        self.busy: list[str] = busy or []
        self.drafts: list[dict] = []
        self.sent: list[dict] = []
        self.events: list[dict] = []
        self._seq = 0

    # --- Sheets -------------------------------------------------------
    def read_sheet(self, spreadsheet_id: str, sheet_name: str | None = None, max_rows: int = 200) -> str:
        if spreadsheet_id not in self.sheets:
            raise LookupError(f"spreadsheet not found: {spreadsheet_id}")
        text = self.sheets[spreadsheet_id]
        rows = list(csv.reader(io.StringIO(text)))
        if not rows:
            return ""
        header, body = rows[0], rows[1:max_rows + 1]
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(header)
        w.writerows(body)
        return out.getvalue()

    # --- Calendar -----------------------------------------------------
    def check_free_busy(self, time_min: str, time_max: str) -> str:
        return json.dumps({"calendar": "primary", "time_min": time_min, "time_max": time_max, "busy": self.busy})

    def create_event(self, title: str, start: str, end: str, description: str = "", attendees: list[str] | None = None) -> dict:
        self._seq += 1
        ev = {
            "id": f"mock-event-{self._seq}",
            "title": title,
            "start": start,
            "end": end,
            "description": description,
            "attendees": attendees or [],
            "sendUpdates": "none",
        }
        self.events.append(ev)
        return ev

    # --- Gmail --------------------------------------------------------
    def create_draft(self, to: list[str], subject: str, body: str) -> dict:
        self._seq += 1
        d = {"id": f"mock-draft-{self._seq}", "to": list(to), "subject": subject, "body": body}
        self.drafts.append(d)
        return d

    def send_draft(self, draft_id: str) -> dict:
        for i, d in enumerate(self.drafts):
            if d["id"] == draft_id:
                self.drafts.pop(i)
                self.sent.append({**d, "message_id": f"mock-sent-{len(self.sent) + 1}"})
                return self.sent[-1]
        raise LookupError(f"draft not found: {draft_id}")


def load_demo_sheet(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8")
