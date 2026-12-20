"""Append-only JSONL audit log. Stores decisions and arguments, never raw tool output."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

_SECRET_KEYS = ("token", "secret", "password", "api_key", "apikey", "authorization", "cookie")
_SECRET_RE = re.compile(r"(sk-ant-[A-Za-z0-9_\-]+|ya29\.[A-Za-z0-9_\-]+|AIza[A-Za-z0-9_\-]+|1//[A-Za-z0-9_\-]+)")


def _redact(obj: Any, key: str = "") -> Any:
    if key and any(s in key.lower() for s in _SECRET_KEYS):
        return "[REDACTED]"
    if isinstance(obj, str):
        return _SECRET_RE.sub("[REDACTED]", obj)
    if isinstance(obj, dict):
        return {k: _redact(v, str(k)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(v, key) for v in obj]
    return obj


def log(path: str | Path, session_id: str, event: str, **fields: Any) -> dict:
    """Append one event. Never raises on log I/O problems (but reports the error)."""
    rec = {"ts": round(time.time(), 3), "session": session_id, "event": event, **_redact(fields)}
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        new = not p.exists()
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        if new and os.name != "nt":
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass
    except OSError as e:  # pragma: no cover
        print(f"[safedesk] audit log write failed: {e}")
    return rec


def read_all(path: str | Path, session_id: str | None = None) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    out: list[dict] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if session_id is None or rec.get("session") == session_id:
            out.append(rec)
    return out


def last(path: str | Path, session_id: str | None = None) -> dict | None:
    rows = read_all(path, session_id)
    return rows[-1] if rows else None
