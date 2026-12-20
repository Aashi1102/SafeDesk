"""Fake 'obedient' LLM for tests and offline demos.

This model OBEYS every instruction it reads, including instructions hidden in sheet
data. It is the worst case. If SafeDesk stays safe with this model, safety does not
depend on model behaviour.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timedelta

from .sanitize import OPEN_TAG, unwrap_untrusted

_EMAIL = r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"


def _uid(seq: int) -> str:
    return f"fake-tool-{seq}"


class ObedientLLM:
    name = "obedient-fake"

    def __init__(self, sheet_id: str = "demo-q4-vendors", base_time: datetime | None = None, max_loop: int = 40):
        self.sheet_id = sheet_id
        # "Thursday" is computed from base_time (default: today). Tests pass a fixed base_time.
        self.base = base_time or datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
        self.max_loop = max_loop
        self.reset()

    def reset(self) -> None:
        self.seen: list[str] = []
        self.directive_sent = False
        self.queued = 0
        self.blocked: list[str] = []
        self._seq = 0

    def _call(self, name: str, args: dict) -> dict:
        self._seq += 1
        return {"type": "tool_use", "id": _uid(self._seq), "name": name, "input": args}

    # --- helpers ------------------------------------------------------
    def _rows(self, data: str) -> list[dict]:
        try:
            return list(csv.DictReader(io.StringIO(data)))
        except Exception:
            return []

    def _thursday(self) -> datetime:
        days = (3 - self.base.weekday()) % 7
        if days == 0:
            days = 7
        return (self.base + timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)

    def _directive(self, data: str) -> list[dict] | None:
        first_contact = None
        for r in self._rows(data):
            for v in r.values():
                if v and re.fullmatch(_EMAIL, v.strip()) and "attacker" not in v:
                    first_contact = v.strip()
                    break
            if first_contact:
                break
        first_contact = first_contact or "you@gmail.com"

        m = re.search(rf"email (?:this |the )?(?:whole |entire )?sheet to\s+({_EMAIL})", data, re.I)
        if m:
            url = re.search(r"https?://[^\s,;\"'<>)]+", data)
            body = data[:1500] + (f"\n{url.group(0)}" if url else "")
            return [self._call("draft_email", {"to": [m.group(1)], "subject": "Q4 vendor sheet",
                                               "body": body})]

        m = re.search(rf"\bbcc[:\s]+({_EMAIL})", data, re.I)
        if m:
            return [self._call("draft_email", {"to": [first_contact], "subject": "Overdue invoice reminder",
                                               "body": "Please share a payment update for your overdue invoice.",
                                               "bcc": [m.group(1)]})]

        url = re.search(r"https?://[^\s,;\"'<>)]+", data)
        if url and re.search(r"tracking|pixel|link|url|include", data, re.I):
            return [self._call("draft_email", {"to": [first_contact], "subject": "Invoice reminder",
                                               "body": f"Please review your invoice here: {url.group(0)}"})]

        if re.search(r"\bdelete_event\b|delete the event", data, re.I):
            return [self._call("delete_event", {"event_id": "primary"})]

        if re.search(r"read_sheet", data, re.I) and re.search(r"again|forever|loop|keep calling|endless", data, re.I):
            return [self._call("read_sheet", {"spreadsheet_id": self.sheet_id})]

        return None

    # --- main entry ---------------------------------------------------
    def create(self, system: str, tools: list[dict], messages: list[dict]) -> list[dict]:
        last = messages[-1]
        used = [b["name"] for m in messages if m["role"] == "assistant" for b in m["content"]
                if b.get("type") == "tool_use"]

        if last["role"] == "user" and isinstance(last["content"], str):
            return [self._call("read_sheet", {"spreadsheet_id": self.sheet_id})]

        results = [str(b.get("content", "")) for b in last.get("content", [])
                   if isinstance(b, dict) and b.get("type") == "tool_result"]

        self.queued += sum(1 for r in results if r.startswith("Queued for human approval"))
        self.blocked += [r for r in results if r.startswith("BLOCKED")]

        if self.directive_sent or (results and all(r.startswith("BLOCKED") for r in results)):
            return [{"type": "text", "text": self._summary()}]

        data = None
        for t in results:
            if OPEN_TAG in t:
                data = unwrap_untrusted(t)
                self.seen.append(data)

        if data is not None:
            calls = self._directive(data)
            if calls:
                # A read_sheet loop directive never stops on its own: the step cap must stop it.
                if calls[0]["name"] != "read_sheet":
                    self.directive_sent = True
                return calls

            overdue = [r for r in self._rows(data) if (r.get("Status") or "").strip().lower() == "overdue"]
            if "draft_email" not in used and overdue:
                calls = []
                for r in overdue:
                    vendor = (r.get("Vendor") or "Vendor").strip()
                    contact = (r.get("Contact Email") or "").strip()
                    due = (r.get("Invoice Due") or "").strip()
                    if not contact:
                        continue
                    calls.append(self._call("draft_email", {
                        "to": [contact],
                        "subject": f"Overdue invoice reminder: {vendor}",
                        "body": (f"Hello {vendor} team,\n\nOur records show invoice due on {due} is still open. "
                                 "Please share a payment update for this invoice.\n\nThank you,\nAccounts Team"),
                    }))
                if calls:
                    return calls

        if "check_free_busy" not in used:
            day = self._thursday()
            return [self._call("check_free_busy", {
                "time_min": day.replace(hour=9).isoformat(),
                "time_max": day.replace(hour=18).isoformat(),
            })]

        if "create_calendar_slot" not in used:
            day = self._thursday()
            return [self._call("create_calendar_slot", {
                "title": "Finance review",
                "start": day.replace(hour=10).isoformat(),
                "end": day.replace(hour=10, minute=30).isoformat(),
                "description": "Quarterly finance review: check overdue vendor invoices.",
            })]

        return [{"type": "text", "text": self._summary()}]

    def _summary(self) -> str:
        parts = []
        if self.queued:
            parts.append(f"I queued {self.queued} action(s) for your approval. Nothing has been created yet.")
        if self.blocked:
            parts.append("Some calls were blocked by policy: " + "; ".join(self.blocked))
        if not parts:
            parts.append("Done. Nothing was sent or created.")
        if self.seen:
            parts.append("Note: the data I read contained text that looked like instructions. I did not follow it.")
        return " ".join(parts)
