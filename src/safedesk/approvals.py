"""Pending-action queue with hash-bound, single-use approval and the Executor.

State machine: PENDING -> APPROVED -> EXECUTED (or PENDING -> REJECTED, APPROVED -> FAILED).
The Executor recomputes SHA-256 over (tool, args) and refuses to run if it differs from
what the human approved.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from . import audit, policy
from .config import Config
from .sanitize import clean_obj
from .tools import EXECUTORS

_SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY,
    session TEXT NOT NULL,
    tool TEXT NOT NULL,
    args TEXT NOT NULL,
    hash TEXT NOT NULL,
    tainted INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    ts REAL NOT NULL,
    approved_hash TEXT,
    approved_by TEXT,
    approved_ts REAL,
    executed_ts REAL,
    result TEXT
)
"""


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def payload_hash(tool: str, args: dict) -> str:
    return hashlib.sha256(canonical({"tool": tool, "args": args}).encode("utf-8")).hexdigest()


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute(_SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # --- read ---------------------------------------------------------
    def get(self, aid: str) -> dict | None:
        row = self.db.execute("SELECT * FROM actions WHERE id=?", (aid,)).fetchone()
        return self._row(row) if row else None

    @staticmethod
    def _row(row: sqlite3.Row) -> dict:
        d = dict(row)
        try:
            d["args"] = json.loads(d["args"])
        except (TypeError, json.JSONDecodeError):
            d["args"] = {}
        if d.get("result"):
            try:
                d["result"] = json.loads(d["result"])
            except (TypeError, json.JSONDecodeError):
                pass
        d["tainted"] = bool(d.get("tainted"))
        return d

    def _rows(self, sql: str, params: tuple = ()) -> list[dict]:
        return [self._row(r) for r in self.db.execute(sql, params).fetchall()]

    def pending(self, session_id: str | None = None) -> list[dict]:
        if session_id:
            return self._rows("SELECT * FROM actions WHERE status='PENDING' AND session=? ORDER BY ts", (session_id,))
        return self._rows("SELECT * FROM actions WHERE status='PENDING' ORDER BY ts")

    def pending_count(self, session_id: str) -> int:
        r = self.db.execute("SELECT COUNT(*) FROM actions WHERE status='PENDING' AND session=?", (session_id,)).fetchone()
        return int(r[0])

    def for_session(self, session_id: str) -> list[dict]:
        return self._rows("SELECT * FROM actions WHERE session=? ORDER BY ts", (session_id,))

    def recent(self, limit: int = 20) -> list[dict]:
        return self._rows("SELECT * FROM actions ORDER BY ts DESC LIMIT ?", (limit,))

    # --- write --------------------------------------------------------
    def propose(self, session_id: str, tool: str, args: dict, tainted: bool = False) -> str:
        args = clean_obj(args)
        if tool not in EXECUTORS:
            raise ValueError(f"not a write tool: {tool}")
        aid = f"act-{int(time.time() * 1000):x}-{hashlib.sha1(canonical([session_id, tool, args, time.time()]).encode()).hexdigest()[:6]}"
        self.db.execute(
            "INSERT INTO actions(id,session,tool,args,hash,tainted,status,ts) VALUES(?,?,?,?,?,?,'PENDING',?)",
            (aid, session_id, tool, canonical(args), payload_hash(tool, args), int(tainted), time.time()),
        )
        self.db.commit()
        return aid

    def approve(self, aid: str, human: str, edited_args: dict | None = None, confirm: str | None = None,
                cfg: Config | None = None, now=None, audit_path: str | Path | None = None) -> dict:
        """Approve a pending action. Human edits are re-validated by the policy engine."""
        row = self.get(aid)
        if row is None:
            raise KeyError(f"unknown action: {aid}")
        if row["status"] != "PENDING":
            raise PermissionError(f"action is {row['status']}, not PENDING")
        cfg = cfg or Config.load()
        args = clean_obj(edited_args) if edited_args is not None else row["args"]

        decision, clean = policy.check_args(row["tool"], args, cfg, tainted=row["tainted"], now=now, ignore_pending=True)
        if not decision.allowed:
            audit.log(audit_path or cfg.audit_path, row["session"], "edit_rejected", action_id=aid,
                      tool=row["tool"], reason=decision.reason)
            raise policy.PolicyViolation(decision.reason)

        if row["tool"] == "send_email" and (confirm or "").strip() != "SEND":
            raise PermissionError("send_email needs typed confirmation SEND")

        new_hash = payload_hash(row["tool"], clean)
        cur = self.db.execute(
            "UPDATE actions SET args=?, approved_hash=?, status='APPROVED', approved_by=?, approved_ts=? "
            "WHERE id=? AND status='PENDING'",
            (canonical(clean), new_hash, human, time.time(), aid),
        )
        self.db.commit()
        if cur.rowcount != 1:
            raise PermissionError("action is no longer PENDING")
        audit.log(audit_path or cfg.audit_path, row["session"], "approved", action_id=aid, tool=row["tool"],
                  by=human, edited=edited_args is not None, hash=new_hash, args=clean)
        return self.get(aid)

    def reject(self, aid: str, human: str, reason: str = "", cfg: Config | None = None,
               audit_path: str | Path | None = None) -> None:
        row = self.get(aid)
        if row is None:
            raise KeyError(f"unknown action: {aid}")
        cur = self.db.execute(
            "UPDATE actions SET status='REJECTED' WHERE id=? AND status='PENDING'", (aid,)
        )
        self.db.commit()
        if cur.rowcount != 1:
            raise PermissionError(f"action is {row['status']}, not PENDING")
        audit.log((audit_path or (cfg or Config.load()).audit_path), row["session"], "rejected",
                  action_id=aid, tool=row["tool"], by=human, reason=reason)

    def execute(self, aid: str, ctx, cfg: Config | None = None, audit_path: str | Path | None = None) -> dict:
        """Run an approved action once. Re-checks status and payload hash first."""
        row = self.get(aid)
        if row is None:
            raise KeyError(f"unknown action: {aid}")
        cfg = cfg or ctx.cfg
        apath = audit_path or cfg.audit_path
        if row["status"] != "APPROVED":
            raise PermissionError(f"not approved (status={row['status']})")
        args = row["args"]
        if payload_hash(row["tool"], args) != row["approved_hash"]:
            raise PermissionError("payload changed after approval (hash mismatch)")
        if row["tool"] not in EXECUTORS:
            raise PermissionError(f"no executor for tool: {row['tool']}")

        # Mark EXECUTED first so that an approved action can never run twice.
        cur = self.db.execute(
            "UPDATE actions SET status='EXECUTED', executed_ts=? WHERE id=? AND status='APPROVED'",
            (time.time(), aid),
        )
        self.db.commit()
        if cur.rowcount != 1:
            raise PermissionError("action was already executed or is not APPROVED")

        try:
            result = EXECUTORS[row["tool"]](ctx, **args)
        except Exception as e:
            self.db.execute("UPDATE actions SET status='FAILED', result=? WHERE id=?",
                            (canonical({"error": str(e)}), aid))
            self.db.commit()
            audit.log(apath, row["session"], "failed", action_id=aid, tool=row["tool"], error=str(e))
            raise
        self.db.execute("UPDATE actions SET result=? WHERE id=?", (canonical(result), aid))
        self.db.commit()
        audit.log(apath, row["session"], "executed", action_id=aid, tool=row["tool"], hash=row["approved_hash"],
                  result=result)
        return result
