"""Google OAuth for calendar-mcp and workspace-mcp: one consent, narrow scopes, encrypted token.

The token is stored only as data/google_token.enc, encrypted with a key derived from
GOOGLE_TOKEN_ENCRYPTION_KEY (Fernet: AES-128-CBC with HMAC-SHA256). Plaintext token
files are never written. credentials.json / token.json are gitignored anyway.

Scopes (narrowest that work, see docs/API_VERIFICATION.md):
    calendar.events.owned  create, change and delete events on calendars you own
    calendar.freebusy      your own availability (freebusy.query)
    gmail.readonly         read the inbox
    gmail.send             send a message (only after an approval in AgentsMind)
    drive.readonly         list, search and read files
    drive.file             upload letters and reports (only files AgentsMind created)
    spreadsheets           read and update the HR sheets you register
Gmail scopes are skipped when mail uses an app password (GMAIL_EMAIL, GMAIL_APP_PASSWORD).

Expired or revoked sign-in (Google answers "invalid_grant")
    Google refuses a refresh token when the user removed access, changed the password, or
    when the OAuth app is still in "Testing" on the consent screen (then refresh tokens
    expire after 7 days). This used to raise RefreshError out of credentials(), which
    crashed calendar-mcp at startup and failed every Drive call. Now the dead token is moved
    aside to google_token.enc.revoked, credentials() returns None (the servers keep running
    on the local calendar / "not connected" Drive), status() reports needs_reauth with the
    reason, and the launcher and Settings > Connections ask for a new sign-in. A temporary
    network failure while refreshing is NOT treated as revoked: the token is kept.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
TOKEN_PATH = Path(os.environ.get("GOOGLE_TOKEN_FILE", str(REPO_ROOT / "data" / "google_token.enc")))
REVOKED_PATH = TOKEN_PATH.with_name(TOKEN_PATH.name + ".revoked")
REAUTH_HINT = ("Google sign-in expired or was revoked. Sign in again (Settings > Connections > Sign in to Google, or "
               "run scripts/google_oauth.py). If this keeps happening every few days, open Google Cloud Console > "
               "APIs & Services > OAuth consent screen and click 'Publish app' (apps in 'Testing' get refresh tokens "
               "that expire after 7 days).")
CLIENT_PATH = Path(os.environ.get("GOOGLE_OAUTH_CLIENT_FILE", str(REPO_ROOT / "secrets" / "google_oauth_client.json")))

BASE_SCOPES = [
    "https://www.googleapis.com/auth/calendar.events.owned",
    "https://www.googleapis.com/auth/calendar.freebusy",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/spreadsheets",
]
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send"]


def consent_scopes() -> list[str]:
    """Gmail scopes are only requested when mail does not go through an app password (IMAP/SMTP)."""
    app_pw = (os.environ.get("GMAIL_EMAIL") or "").strip() and (os.environ.get("GMAIL_APP_PASSWORD") or "").strip()
    return BASE_SCOPES + ([] if app_pw else GMAIL_SCOPES)


SCOPES = BASE_SCOPES + GMAIL_SCOPES  # everything any tool may ask for
log = logging.getLogger("google")


def _fernet():
    from cryptography.fernet import Fernet

    secret = (os.environ.get("GOOGLE_TOKEN_ENCRYPTION_KEY") or "").strip()
    if len(secret) < 24:
        raise RuntimeError("Set GOOGLE_TOKEN_ENCRYPTION_KEY (24+ characters) to store the Google token encrypted.")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def save_token(info: dict[str, Any]) -> None:
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = TOKEN_PATH.with_name(TOKEN_PATH.name + ".tmp")
    tmp.write_bytes(_fernet().encrypt(json.dumps(info).encode()))
    os.replace(tmp, TOKEN_PATH)  # atomic: calendar-mcp and workspace-mcp may refresh at the same moment
    REVOKED_PATH.unlink(missing_ok=True)


def _mark_revoked(reason: str) -> None:
    """Move a token Google no longer accepts out of the way, so every server stops retrying it."""
    try:
        if TOKEN_PATH.is_file():
            os.replace(TOKEN_PATH, REVOKED_PATH)
        else:
            REVOKED_PATH.write_text("", encoding="utf-8")
        REVOKED_PATH.with_suffix(".reason").write_text(reason[:300], encoding="utf-8")
    except OSError as exc:  # another server moved it first
        log.debug("could not move revoked token: %s", exc)
    log.error("%s (Google said: %s)", REAUTH_HINT, reason[:200])


def refresh_error_types() -> tuple[type[BaseException], ...]:
    """google.auth's RefreshError, or nothing when the Google libraries are not installed."""
    try:
        from google.auth.exceptions import RefreshError
    except ImportError:
        return ()
    return (RefreshError,)


def on_refresh_error(exc: BaseException) -> str:
    """A running server's Google call was refused because the sign-in died: remember it, return the user text."""
    _mark_revoked(str(exc.args[0] if getattr(exc, "args", None) else exc))
    return REAUTH_HINT


def revoked_reason() -> str:
    """Why the last sign-in stopped working ('' when it did not)."""
    if not REVOKED_PATH.exists() or TOKEN_PATH.is_file():
        return ""
    r = REVOKED_PATH.with_suffix(".reason")
    return r.read_text(encoding="utf-8").strip() if r.is_file() else "expired or revoked"


def load_token() -> dict[str, Any] | None:
    if not TOKEN_PATH.is_file():
        return None
    try:
        return json.loads(_fernet().decrypt(TOKEN_PATH.read_bytes()))
    except Exception as exc:  # noqa: BLE001 - wrong key or corrupt file: fall back to sandbox
        log.error("Google token could not be decrypted (%s). Re-run scripts/google_oauth.py.", type(exc).__name__)
        return None


def credentials(required_scopes: list[str]):
    """Return refreshed google.oauth2 Credentials, or None when Google is not set up (sandbox mode)."""
    info = load_token()
    if not info:
        return None
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = Credentials.from_authorized_user_info(info)  # the scopes the user actually granted
    missing = set(required_scopes) - set(creds.scopes or info.get("scopes") or [])
    if missing:
        log.warning("Google sign-in lacks %s; sign in to Google again from AgentsMind to add it.",
                    ", ".join(sorted(m.rsplit("/", 1)[1] for m in missing)))
        return None
    if (creds.expired or not creds.token) and creds.refresh_token:
        from google.auth.exceptions import RefreshError, TransportError

        try:
            creds.refresh(Request())
        except RefreshError as exc:
            # invalid_grant / unauthorized_client / deleted_client: the token will never work again
            _mark_revoked(str(exc.args[0] if exc.args else exc))
            return None
        except TransportError as exc:  # offline or DNS trouble: keep the token, try again on the next call
            log.warning("Google token refresh failed (network: %s); will retry.", type(exc).__name__)
            return None
        save_token(json.loads(creds.to_json()))
    elif creds.expired and not creds.refresh_token:
        _mark_revoked("the saved sign-in has no refresh token")
        return None
    return creds if creds.valid else None


def run_consent_flow() -> None:
    """Interactive one-time consent (opens a browser on this computer)."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not CLIENT_PATH.is_file():
        raise SystemExit(f"Put your OAuth client file (Desktop app) at {CLIENT_PATH} first.")
    scopes = consent_scopes()
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_PATH), scopes)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline",
                                  success_message="AgentsMind is connected to Google. You can close this tab.")
    if not creds.refresh_token:
        raise SystemExit("Google did not return a refresh token. Remove AgentsMind at "
                         "https://myaccount.google.com/permissions and run the sign-in again.")
    save_token(json.loads(creds.to_json()))
    REVOKED_PATH.with_suffix(".reason").unlink(missing_ok=True)
    granted = creds.scopes or scopes
    print(f"Google access saved (encrypted) to {TOKEN_PATH}. Scopes: {', '.join(s.rsplit('/', 1)[1] for s in granted)}")


def status(check: bool = False) -> dict[str, Any]:
    """What the Google sign-in covers, for the UI and the launcher (no secrets).

    check=True also asks Google whether the saved sign-in still works (one token refresh), so an expired or
    revoked sign-in shows as needs_reauth instead of "signed in".
    """
    info = None
    try:
        info = load_token()
    except RuntimeError:
        info = None
    if info and check:
        try:
            if credentials([]) is None and not TOKEN_PATH.is_file():
                info = None  # refresh was refused: moved aside by credentials()
        except Exception as exc:  # noqa: BLE001 - status must never fail
            log.warning("Google sign-in check failed: %s", type(exc).__name__)
    granted = set((info or {}).get("scopes") or [])
    names = {"calendar": BASE_SCOPES[0], "drive": BASE_SCOPES[2], "drive_upload": BASE_SCOPES[3],
             "sheets": BASE_SCOPES[4], "gmail_api": GMAIL_SCOPES[0]}
    reason = "" if info else revoked_reason()
    return {"client_file": CLIENT_PATH.is_file(), "signed_in": bool(info),
            "needs_reauth": bool(reason), "reauth_reason": reason, "hint": REAUTH_HINT if reason else "",
            "scopes": {k: v in granted for k, v in names.items()},
            "missing": [k for k, v in names.items() if v not in granted and v in consent_scopes()]}
