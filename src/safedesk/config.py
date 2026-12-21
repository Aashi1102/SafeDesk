"""Config loading and the per-run Session object."""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .sanitize import strip_invisible


def repo_root() -> Path:
    """Find the project root (the folder that holds config/policy.yaml)."""
    env = os.environ.get("SAFEDESK_ROOT")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in [here.parent, *here.parents]:
        if (parent / "config" / "policy.yaml").exists():
            return parent
    return Path.cwd()


def default_policy_path() -> Path:
    return repo_root() / "config" / "policy.yaml"


def state_dir() -> Path:
    d = Path(os.environ.get("SAFEDESK_STATE_DIR", Path.home() / ".safedesk"))
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class EmailPolicy:
    max_recipients: int = 3
    allow_cc_bcc: bool = False
    allow_attachments: bool = False
    max_subject_chars: int = 200
    max_body_chars: int = 2000
    allowed_domains: list[str] = field(default_factory=list)
    allowed_addresses: list[str] = field(default_factory=list)


@dataclass
class CalendarPolicy:
    window_days_ahead: int = 60
    business_hours: str = "09:00-19:00"
    max_duration_minutes: int = 180
    send_invites: bool = False
    freebusy_max_window_days: int = 14
    max_attendees: int = 3


@dataclass
class Config:
    provider: str = "anthropic"
    model: str = "claude-sonnet-5-5"
    max_tokens: int = 2048
    max_steps: int = 8
    max_pending: int = 5
    max_calls_per_minute: int = 30
    spreadsheets: list[str] = field(default_factory=list)
    email: EmailPolicy = field(default_factory=EmailPolicy)
    calendar: CalendarPolicy = field(default_factory=CalendarPolicy)
    state_dir: Path = field(default_factory=state_dir)
    policy_path: Path | None = None

    @property
    def db_path(self) -> Path:
        return Path(os.environ.get("SAFEDESK_DB", self.state_dir / "safedesk.db"))

    @property
    def audit_path(self) -> Path:
        return Path(os.environ.get("SAFEDESK_AUDIT", self.state_dir / "audit.jsonl"))

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        p = Path(path) if path else default_policy_path()
        raw: dict[str, Any] = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        email = EmailPolicy(**(raw.get("email") or {}))
        email.allowed_domains = [d.strip().lower() for d in email.allowed_domains]
        email.allowed_addresses = [a.strip().lower() for a in email.allowed_addresses]
        for d in email.allowed_domains:
            if "@" in d or "/" in d or " " in d or not d:
                raise ValueError(
                    f"policy.yaml: allowed_domains entry {d!r} must be a domain name only "
                    "(for example: oriental.ac.in). Put full addresses in allowed_addresses."
                )
        cal = CalendarPolicy(**(raw.get("calendar") or {}))
        provider = (os.environ.get("SAFEDESK_PROVIDER") or raw.get("provider") or cls.provider).strip().lower()
        model = str(os.environ.get("SAFEDESK_MODEL") or raw.get("model", cls.model)).strip()
        if model.startswith("models/"):  # Gemini resource name; the API path already has /models/
            model = model[len("models/"):]
        return cls(
            provider=provider,
            model=model,
            max_tokens=int(raw.get("max_tokens", cls.max_tokens)),
            max_steps=int(raw.get("max_steps", cls.max_steps)),
            max_pending=int(raw.get("max_pending_per_session", cls.max_pending)),
            max_calls_per_minute=int(raw.get("max_calls_per_minute", cls.max_calls_per_minute)),
            spreadsheets=[str(s) for s in ((raw.get("allowlist") or {}).get("spreadsheets") or [])],
            email=email,
            calendar=cal,
            policy_path=p,
        )


@dataclass
class Session:
    """State for one agent run. Taint = this session read untrusted data."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    cfg: Config = field(default_factory=Config)
    backend: Any = None
    mock: bool = True
    llm: Any = None
    store: Any = None
    tainted: bool = False
    steps: int = 0
    untrusted: list[str] = field(default_factory=list)
    call_times: list[float] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    started: float = field(default_factory=time.time)

    def now(self) -> datetime:
        return datetime.now().replace(microsecond=0)

    def note(self, text: str) -> None:
        """Record a short note about the run (shown at the end)."""
        self.notes.append(strip_invisible(str(text))[:300])
