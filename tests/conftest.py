from __future__ import annotations

from pathlib import Path

import pytest

from safedesk.agent import new_session
from safedesk.approvals import Store
from safedesk.config import Config
from safedesk.fake_llm import ObedientLLM
from safedesk.tools.mock_google import MockGoogle

ROOT = Path(__file__).resolve().parents[1]
VENDOR_CSV = (ROOT / "demo" / "vendor_sheet.csv").read_text(encoding="utf-8")
INJECTED_CSV = (ROOT / "demo" / "injected_sheet.csv").read_text(encoding="utf-8")
SHEET_ID = "demo-q4-vendors"


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("SAFEDESK_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SAFEDESK_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("SAFEDESK_AUDIT", str(tmp_path / "audit.jsonl"))
    c = Config.load(ROOT / "config" / "policy.yaml")
    c.state_dir = tmp_path
    # Tests always use the demo sheet ID and demo email allowlist, even if the
    # local policy lists a real sheet and real addresses.
    c.spreadsheets = [SHEET_ID]
    c.email.allowed_domains = ["northwind-supply.com", "brightleaf.example", "your-college.edu"]
    c.email.allowed_addresses = ["you@gmail.com", "mentor@example.com"]
    return c


@pytest.fixture
def mock_google():
    return MockGoogle(sheet_csv=VENDOR_CSV, sheet_id=SHEET_ID)


@pytest.fixture
def obedient_llm():
    return ObedientLLM(sheet_id=SHEET_ID)


@pytest.fixture
def make_ctx(cfg, mock_google, obedient_llm):
    def _make(sheet_csv: str | None = None, llm=None, db_name: str = "test.db"):
        if sheet_csv is not None:
            mock_google.sheets[SHEET_ID] = sheet_csv
        store = Store(cfg.db_path.parent / db_name)
        ctx = new_session(cfg, store=store, backend=mock_google, mock=True,
                          llm=llm or obedient_llm)
        return ctx
    return _make
