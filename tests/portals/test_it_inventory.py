"""IT Helpdesk inventory and company accounts: laptop stock, issuing laptops, account directory and the REST API."""
from __future__ import annotations

from phelpers import H, web_login

DEV = {"employee_name": "Sara Khan", "employee_email": "sara.khan@example.com", "department": "Engineering",
       "profile": "developer"}


def test_new_installation_has_synthetic_laptop_stock(it):
    d = it.get("/api/v1/assets", headers=H).json()
    assert len(d["items"]) == 8 and d["in_stock"] == 8
    assert all(a["serial"].startswith("SYN-") for a in d["items"])  # invented serials, never real ones


def test_developer_gets_the_biggest_laptop_with_dev_tools_and_access(it):
    r = it.post("/api/v1/assets/assign-laptop", headers={**H, "Idempotency-Key": "onb-sara-laptop"}, json=DEV)
    assert r.status_code == 201
    a = r.json()["asset"]
    assert r.json()["assigned"] and a["status"] == "assigned" and a["ram_gb"] == 32
    assert a["assigned_to_email"] == "sara.khan@example.com"
    assert {"Python 3.12", "Visual Studio Code", "Git", "Docker Desktop"} <= set(a["software"])
    assert {"GitHub organisation", "VPN"} <= set(a["access"])
    assert it.get("/api/v1/assets", headers=H).json()["in_stock"] == 7


def test_the_same_request_or_person_never_gets_a_second_laptop(it):
    first = it.post("/api/v1/assets/assign-laptop", headers={**H, "Idempotency-Key": "onb-sara-laptop"}, json=DEV)
    again = it.post("/api/v1/assets/assign-laptop", headers={**H, "Idempotency-Key": "onb-sara-laptop"}, json=DEV)
    other_key = it.post("/api/v1/assets/assign-laptop", headers={**H, "Idempotency-Key": "another-key-1"}, json=DEV)
    assert again.status_code == 200 and not again.json()["assigned"]
    assert again.json()["asset"]["tag"] == first.json()["asset"]["tag"] == other_key.json()["asset"]["tag"]
    assert it.get("/api/v1/assets", headers=H).json()["in_stock"] == 7


def test_out_of_stock_is_refused_with_a_clear_message(it):
    for i in range(8):
        body = {**DEV, "employee_name": f"Dev {i}", "employee_email": f"dev{i}@example.com"}
        assert it.post("/api/v1/assets/assign-laptop", headers={**H, "Idempotency-Key": f"k-dev-{i}"},
                       json=body).status_code == 201
    r = it.post("/api/v1/assets/assign-laptop", headers={**H, "Idempotency-Key": "k-dev-9"},
                json={**DEV, "employee_email": "late@example.com"})
    assert r.status_code == 409 and "No laptop is in stock" in r.text


def test_company_account_gets_firstname_lastname_and_a_number_when_taken(it):
    body = {"full_name": "Sara Khan", "personal_email": "sara.khan@example.com", "department": "Engineering",
            "job_title": "Python Developer", "domain": "agentsmind.example.com", "profile": "developer"}
    r = it.post("/api/v1/accounts", headers={**H, "Idempotency-Key": "onb-sara-acct"}, json=body)
    assert r.status_code == 201
    acct = r.json()["account"]
    assert acct["email"] == "sara.khan@agentsmind.example.com" and acct["status"] == "mailbox_pending"
    assert "Google Workspace" in acct["note"] and "GitHub organisation" in acct["access"]
    again = it.post("/api/v1/accounts", headers={**H, "Idempotency-Key": "onb-sara-acct-2"}, json=body)
    assert again.status_code == 200 and again.json()["account"]["email"] == acct["email"]  # same person: same account
    other = it.post("/api/v1/accounts", headers={**H, "Idempotency-Key": "onb-sara-2"},
                    json={**body, "personal_email": "another.sara@example.com"})
    assert other.json()["account"]["email"] == "sara.khan2@agentsmind.example.com"


def test_inventory_api_needs_the_key_and_validates_input(it):
    assert it.get("/api/v1/assets").status_code == 401
    bad = it.post("/api/v1/accounts", headers=H, json={"full_name": "X Y", "domain": "not a domain"})
    assert bad.status_code == 422


def test_staff_inventory_page_lists_laptops_and_accounts(it):
    it.post("/api/v1/assets/assign-laptop", headers={**H, "Idempotency-Key": "onb-sara-laptop"}, json=DEV)
    assert it.get("/staff/inventory", follow_redirects=False).status_code in (302, 303)  # staff only
    web_login(it, "/staff/login")
    page = it.get("/staff/inventory")
    assert page.status_code == 200 and "Inventory and accounts" in page.text
    assert "7 in stock of 8" in page.text and "sara.khan@example.com" in page.text
