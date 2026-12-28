"""Self sign-up: the account waits for an administrator, who approves it with a role or rejects it."""
from __future__ import annotations

import pytest
from bhelpers import auth_header, login

PW = "Plenty-Long-Passw0rd"


@pytest.fixture(autouse=True)
def _fresh_rate_limit():
    from agentsmind.auth import service

    service._SIGNUPS.clear()
    yield
    service._SIGNUPS.clear()


def signup(client, email="nida.hr@company.pk", **kw):
    body = {"full_name": "Nida Hassan", "email": email, "password": PW, "department": "hr",
            "reason": "New HR officer", **kw}
    return client.post("/api/auth/signup", json=body)


def test_signup_waits_for_approval_then_signs_in_with_the_chosen_role(client, admin_token):
    r = signup(client)
    assert r.status_code == 202 and "administrator" in r.json()["message"]
    early = login(client, "nida.hr@company.pk", PW)
    assert early.status_code == 403 and "waiting for an administrator" in early.text
    h = auth_header(admin_token)
    users = client.get("/api/admin/users", headers=h).json()["items"]
    me = users[0]  # requests waiting for approval are listed first
    assert me["email"] == "nida.hr@company.pk" and me["signup_status"] == "pending" and not me["is_active"]
    assert me["signup_note"] == "Asked for HR access: New HR officer"
    ok = client.post(f"/api/admin/users/{me['id']}/approve", headers=h, json={"roles": ["hr"]})
    assert ok.status_code == 200 and ok.json()["roles"] == ["hr"] and ok.json()["is_active"]
    tok = login(client, "nida.hr@company.pk", PW)
    assert tok.status_code == 200 and tok.json()["user"]["roles"] == ["hr"]
    box = client.get("/api/admin/outbox", headers=h).json()["items"]
    assert any(m["to"] == "nida.hr@company.pk" and "approved" in m["subject"] for m in box)
    again = client.post(f"/api/admin/users/{me['id']}/approve", headers=h, json={"roles": ["admin"]})
    assert again.status_code == 409  # only a waiting request can be approved


def test_rejected_signup_cannot_sign_in(client, admin_token):
    signup(client)
    h = auth_header(admin_token)
    uid = client.get("/api/admin/users", headers=h).json()["items"][0]["id"]
    assert client.post(f"/api/admin/users/{uid}/reject", headers=h).json()["signup_status"] == "rejected"
    r = login(client, "nida.hr@company.pk", PW)
    assert r.status_code == 403 and "not approved" in r.text


def test_only_an_administrator_approves(client, admin_token, make_user):
    signup(client)
    uid = client.get("/api/admin/users", headers=auth_header(admin_token)).json()["items"][0]["id"]
    make_user("hira.hr@company.pk", ["hr"])
    hr = auth_header(login(client, "hira.hr@company.pk", PW).json()["access_token"])
    assert client.post(f"/api/admin/users/{uid}/approve", headers=hr, json={"roles": ["hr"]}).status_code == 403


def test_existing_email_gets_the_same_answer_and_nothing_changes(client, admin_token, make_user):
    make_user("taken@company.pk", ["finance"])
    r = signup(client, email="taken@company.pk", department="employee")
    assert r.status_code == 202  # same answer: the form does not reveal who has an account
    u = next(x for x in client.get("/api/admin/users", headers=auth_header(admin_token)).json()["items"]
             if x["email"] == "taken@company.pk")
    assert u["roles"] == ["finance"] and u["signup_status"] == "" and u["is_active"]


def test_weak_password_unknown_department_and_rate_limit(client):
    assert signup(client, password="short").status_code == 422
    assert signup(client, department="admin").status_code == 422  # nobody can ask for admin
    for i in range(5):
        assert signup(client, email=f"user{i}@company.pk").status_code == 202
    r = signup(client, email="user9@company.pk")
    assert r.status_code == 429


def test_allowed_domains_and_turning_signup_off(client, monkeypatch):
    from agentsmind.settings import reset_settings_cache

    monkeypatch.setenv("SIGNUP_ALLOWED_DOMAINS", "company.pk")
    reset_settings_cache()
    r = signup(client, email="someone@gmail.com")
    assert r.status_code == 422 and "@company.pk" in r.text
    assert signup(client, email="ok@company.pk").status_code == 202
    monkeypatch.setenv("SIGNUP_ENABLED", "false")
    reset_settings_cache()
    assert signup(client, email="ok2@company.pk").status_code == 403
    reset_settings_cache()
