"""Regression: an expired or revoked Google sign-in ('invalid_grant') must not crash calendar-mcp or break Drive.

Before the fix, credentials() let google.auth's RefreshError escape: calendar-mcp died at startup
("Token has been expired or revoked") and every Drive call failed, so Calendar and Drive showed as
not connected with no hint why. Now the dead token is moved aside, the servers keep running, and
status() says a new sign-in is needed (and why).
"""
from __future__ import annotations

import json
import os

import pytest

pytest.importorskip("google.auth")
pytest.importorskip("cryptography")


@pytest.fixture
def g(tmp_path, monkeypatch):
    from mcp_servers import google_common as gc

    monkeypatch.setenv("GOOGLE_TOKEN_ENCRYPTION_KEY", "k" * 40)
    monkeypatch.setattr(gc, "TOKEN_PATH", tmp_path / "google_token.enc")
    monkeypatch.setattr(gc, "REVOKED_PATH", tmp_path / "google_token.enc.revoked")
    monkeypatch.setattr(gc, "CLIENT_PATH", tmp_path / "client.json")
    monkeypatch.delenv("GMAIL_EMAIL", raising=False)
    return gc


def _save_expired(gc, scopes=None):
    gc.save_token({"token": "old-access", "refresh_token": "refresh-1", "client_id": "cid.apps.googleusercontent.com",
                   "client_secret": "s", "token_uri": "https://oauth2.googleapis.com/token",
                   "scopes": scopes or gc.SCOPES, "expiry": "2020-01-01T00:00:00Z"})


def _refresh_raises(monkeypatch, exc):
    from google.oauth2.credentials import Credentials

    def boom(self, request):
        raise exc
    monkeypatch.setattr(Credentials, "refresh", boom)


def test_invalid_grant_returns_none_and_moves_token_aside(g, monkeypatch):
    from google.auth.exceptions import RefreshError

    _save_expired(g)
    _refresh_raises(monkeypatch, RefreshError("invalid_grant: Token has been expired or revoked.",
                                              {"error": "invalid_grant"}))
    assert g.credentials(g.BASE_SCOPES[:1]) is None  # no exception
    assert not g.TOKEN_PATH.exists() and g.REVOKED_PATH.exists()
    s = g.status()
    assert s["signed_in"] is False and s["needs_reauth"] is True
    assert "invalid_grant" in s["reauth_reason"] and "Publish app" in s["hint"]
    assert g.credentials(g.BASE_SCOPES[:1]) is None  # later calls stay quiet: no token to try


def test_network_error_keeps_the_token(g, monkeypatch):
    from google.auth.exceptions import TransportError

    _save_expired(g)
    _refresh_raises(monkeypatch, TransportError("dns failure"))
    assert g.credentials(g.BASE_SCOPES[:1]) is None
    assert g.TOKEN_PATH.exists() and not g.REVOKED_PATH.exists()  # will retry later
    assert g.status()["needs_reauth"] is False


def test_successful_refresh_is_saved_atomically(g, monkeypatch):
    from google.oauth2.credentials import Credentials

    _save_expired(g)

    def ok(self, request):
        import datetime as dt

        self.token = "new-access"
        self.expiry = dt.datetime.utcnow() + dt.timedelta(hours=1)
    monkeypatch.setattr(Credentials, "refresh", ok)
    c = g.credentials(g.BASE_SCOPES[:1])
    assert c is not None and c.token == "new-access"
    assert g.load_token()["token"] == "new-access"
    assert not list(g.TOKEN_PATH.parent.glob("*.tmp"))


def test_new_sign_in_clears_the_revoked_state(g, monkeypatch):
    from google.auth.exceptions import RefreshError

    _save_expired(g)
    _refresh_raises(monkeypatch, RefreshError("invalid_grant"))
    g.credentials([])
    assert g.status()["needs_reauth"]
    _save_expired(g)  # what run_consent_flow does after the browser sign-in
    s = g.status()
    assert s["signed_in"] and not s["needs_reauth"]


def test_status_check_detects_a_dead_sign_in(g, monkeypatch):
    from google.auth.exceptions import RefreshError

    _save_expired(g)
    assert g.status()["signed_in"]  # without check, the file alone looks fine
    _refresh_raises(monkeypatch, RefreshError("invalid_grant"))
    s = g.status(check=True)
    assert s["signed_in"] is False and s["needs_reauth"] is True


def test_calendar_starts_on_local_calendar_instead_of_crashing(g, monkeypatch, tmp_path):
    from google.auth.exceptions import RefreshError

    from mcp_servers.calendar_mcp import backends as cal

    _save_expired(g)
    _refresh_raises(monkeypatch, RefreshError("invalid_grant: Token has been expired or revoked."))
    monkeypatch.setenv("CALENDAR_MODE", "auto")
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setattr(cal, "LocalCalendar", lambda *a, **k: type("L", (), {"mode": "local"})())
    b = cal.choose_backend()  # used to raise RefreshError and kill calendar-mcp
    assert b.mode == "local"


def test_workspace_drive_reports_not_connected_instead_of_crashing(g, monkeypatch, tmp_path):
    from google.auth.exceptions import RefreshError

    from mcp_servers.workspace_mcp import backends as ws

    _save_expired(g)
    _refresh_raises(monkeypatch, RefreshError("invalid_grant"))
    monkeypatch.setenv("WORKSPACE_MODE", "auto")
    monkeypatch.setenv("DEMO_MODE", "false")
    d = ws.choose("drive")
    assert d.mode == "not_connected"


def test_running_server_turns_refresh_error_into_a_clear_tool_error(g, monkeypatch):
    """Token revoked while calendar-mcp runs: the call fails with the sign-in hint and the backend is dropped."""
    from google.auth.exceptions import RefreshError
    from mcp.server.mcpserver.exceptions import ToolError

    monkeypatch.setenv("CALENDAR_MCP_TOKEN", "t" * 32)
    from mcp_servers.calendar_mcp import server as srv

    _save_expired(g)

    class Dead:
        mode = "google"

        def list_events(self, *a, **k):
            raise RefreshError("invalid_grant: Token has been expired or revoked.")

    srv._backend = Dead()
    with pytest.raises(ToolError, match="Sign in again"):
        srv._guard(srv._backend.list_events)
    assert srv._backend is None and g.REVOKED_PATH.exists()


def test_workspace_guard_turns_refresh_error_into_a_clear_tool_error(g, monkeypatch):
    from google.auth.exceptions import RefreshError
    from mcp.server.mcpserver.exceptions import ToolError

    monkeypatch.setenv("WORKSPACE_MCP_TOKEN", "t" * 32)
    from mcp_servers.workspace_mcp import server as srv

    class Dead:
        mode = "google"

        def read(self, file_id):
            raise RefreshError("invalid_grant")

    srv._drive = Dead()
    with pytest.raises(ToolError, match="expired or was revoked"):
        srv._guard(srv._drive.read, "x")
    assert srv._drive is None


def test_token_file_never_holds_plaintext(g):
    _save_expired(g)
    raw = g.TOKEN_PATH.read_bytes()
    assert b"refresh-1" not in raw and json.loads(json.dumps(g.load_token()))["refresh_token"] == "refresh-1"
    assert os.path.getsize(g.TOKEN_PATH) > 0
