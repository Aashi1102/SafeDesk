"""Google OAuth helpers. Tokens live in ~/.safedesk/ and are never put in prompts or logs.

Two separate tokens:
  read_token.json  - spreadsheets.readonly + calendar.freebusy (agent process)
  write_token.json - gmail.compose + calendar.events (Executor only)
"""

from __future__ import annotations

import os
from pathlib import Path

READ_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/calendar.freebusy",
]
WRITE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar.events",
]


def token_dir() -> Path:
    d = Path(os.environ.get("SAFEDESK_STATE_DIR", Path.home() / ".safedesk"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_service(api: str, version: str, scopes: list[str], token_name: str):
    """Build a Google API client from a cached token, or run the installed-app OAuth flow."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    secrets = Path(os.environ.get("GOOGLE_CLIENT_SECRETS", token_dir() / "client_secret.json"))
    token_path = token_dir() / token_name
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), scopes)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not secrets.exists():
                raise FileNotFoundError(
                    f"Google OAuth client file missing: {secrets}. "
                    "Download it from Google Cloud Console (OAuth client, Desktop app) "
                    "and save it there. Or run with --mock."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(secrets), scopes)
            creds = flow.run_local_server(port=0)
        token_path.write_text(creds.to_json(), encoding="utf-8")
        try:
            os.chmod(token_path, 0o600)
        except OSError:
            pass
    return build(api, version, credentials=creds, cache_discovery=False)
