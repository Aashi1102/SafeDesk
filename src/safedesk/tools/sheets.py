"""read_sheet: READ tool. Uses the read-only token. Output is untrusted data."""

from __future__ import annotations

import csv
import io

from .google_auth import READ_SCOPES, get_service


def read_sheet(ctx, spreadsheet_id: str, sheet_name: str | None = None, max_rows: int = 500) -> str:
    if ctx.mock:
        return ctx.backend.read_sheet(spreadsheet_id=spreadsheet_id, sheet_name=sheet_name, max_rows=max_rows)

    svc = get_service("sheets", "v4", READ_SCOPES, "read_token.json")
    rng = f"'{sheet_name}'!A1:Z{max_rows + 1}" if sheet_name else f"A1:Z{max_rows + 1}"
    resp = svc.spreadsheets().values().get(spreadsheetId=spreadsheet_id, range=rng).execute()
    rows = resp.get("values", [])
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    for r in rows[: max_rows + 1]:
        w.writerow(r + [""] * (width - len(r)))
    return out.getvalue()
