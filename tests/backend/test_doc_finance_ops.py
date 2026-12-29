"""Document and finance operations end to end through the assistant, approvals and the gateway:
auto-filing, missing documents, the document vault, policy acknowledgement (with the public link), purchase
requests with the approval chain, salary advances in payroll, sales tax invoices and salary certificates."""
from __future__ import annotations

import json
import re
from datetime import date

import pytest
from bhelpers import ROOT, auth_header, login
from sandbox_executors import register

PW = "Plenty-Long-Passw0rd"


@pytest.fixture(autouse=True)
def _executors(tmp_path, monkeypatch):
    import sys

    sys.path.insert(0, str(ROOT))
    from agentsmind.agents import gateway
    from agentsmind.finance import service as F
    from agentsmind.hr import letters

    saved = dict(gateway.EXECUTORS)
    register(tmp_path, monkeypatch)
    monkeypatch.setattr(letters, "DOCS_DIR", tmp_path / "hr_documents")
    monkeypatch.setattr(F, "DOCS", tmp_path / "finance_documents")
    from mcp_servers.workspace_mcp import backends as b
    from mcp_servers.workspace_mcp.imap_mail import safe_attachment

    def save(a, key):
        assert key, "drive_save_file needs an idempotency key"
        return {**b.sandbox_save(safe_attachment(a["path"]), a["folder"], a["name"]), "simulated": True}

    gateway.register_executor("drive_save_file", save)
    yield
    gateway.EXECUTORS.clear()
    gateway.EXECUTORS.update(saved)


def _u(make_user, client, email, roles):
    u = make_user(email, roles)
    return {"id": u["id"], "h": auth_header(login(client, email=u["email"], password=PW).json()["access_token"])}


@pytest.fixture
def hr(make_user, client):
    return _u(make_user, client, "hira.hr@company.pk", ["hr"])


@pytest.fixture
def fin(make_user, client):
    return _u(make_user, client, "sana.finance@company.pk", ["finance"])


@pytest.fixture
def fin2(make_user, client):
    return _u(make_user, client, "kamran.finance@company.pk", ["finance"])


@pytest.fixture
def it(make_user, client):
    return _u(make_user, client, "bilal.it@company.pk", ["it"])


@pytest.fixture
def admin(admin_token):
    return {"h": auth_header(admin_token)}


def say(client, h, text, attachments=None):
    r = client.post("/api/assistant/messages", headers=h, json={"text": text, "attachments": attachments or []})
    assert r.status_code == 200, r.text
    return r.json()


def card(out, kind):
    return next(c for c in out["cards"] if c["kind"] == kind)


def approve(client, h, c):
    assert c["kind"] == "approval", c
    r = client.post(f"/api/approvals/{c['approval']['id']}/approve", headers=h, json={})
    assert r.status_code == 200, r.text
    return r.json()


def outcome(res):
    assert (res.get("outcome") or {}).get("status") == "ok", res
    return res["approval"]["result"]


def employee(client, h, name, email, salary=150000, joining="2026-07-01", **kw):
    r = client.post("/api/hr/employees", headers=h, json={"full_name": name, "email": email, "status": "active",
                                                          "joining_date": joining, "monthly_salary": salary,
                                                          "job_title": "Developer", "department": "Engineering", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def upload(client, h, name, text):
    r = client.post("/api/assistant/attachments", headers=h, files={"file": (name, text.encode(), "text/plain")})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def outbox(tmp_path):
    p = tmp_path / "workspace_sandbox_outbox.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


# ---------------------------------------------------------------------------- documents

def test_auto_filing_recognises_each_file_and_files_it_after_approval(client, hr, tmp_path, db, make_user):
    from agentsmind.db.ops_models import EmployeeDocument

    employee(client, hr["h"], "Sara Khan", "sara@company.pk")
    inv = upload(client, hr["h"], "bill_october.txt", "TAX INVOICE\nInvoice No: 4471\nBill to: AgentsMind\n"
                                                    "Subtotal 100,000\nSales tax 18% 18,000\nAmount due 118,000")
    cnic = upload(client, hr["h"], "CNIC_Sara_Khan.txt", "Computerized National Identity Card\nName: Sara Khan\n"
                                                         "42101-1234567-8")
    out = say(client, hr["h"], "File these in Drive", [inv, cnic])
    table = card(out, "result")
    rows = {r["file"]: r for r in table["data"]["rows"]}
    assert rows["bill_october.txt"]["recognised as"] == "Invoice"
    assert rows["bill_october.txt"]["folder"] == "Finance/Invoices"
    assert rows["CNIC_Sara_Khan.txt"]["recognised as"] == "CNIC copy"
    assert rows["CNIC_Sara_Khan.txt"]["folder"] == "HR/Employee Documents/Sara Khan"
    assert not (tmp_path / "drive_filed").exists()  # nothing filed before approval
    r = outcome(approve(client, hr["h"], card(out, "approval")))
    assert r["ok"] == 2 and r["failed"] == 0
    assert (tmp_path / "drive_filed" / "Finance" / "Invoices" / "bill_october.txt").is_file()
    assert (tmp_path / "drive_filed" / "HR" / "Employee Documents" / "Sara Khan" / "CNIC_Sara_Khan.txt").is_file()
    docs = list(db.query(EmployeeDocument))
    assert {d.doc_type for d in docs} == {"invoice", "cnic"}
    assert next(d for d in docs if d.doc_type == "cnic").employee_id is not None
    assert card(say(client, hr["h"], "Find files about bill_october"), "denied")  # browsing Drive: Documents team
    docs_team = _u(make_user, client, "dua.documents@company.pk", ["documents"])
    found = say(client, docs_team["h"], "Find files about bill_october")
    assert "bill_october.txt" in json.dumps(found)  # the sandbox Drive now holds the filed copy


def test_a_wrong_guess_can_be_corrected(client, hr):
    a = upload(client, hr["h"], "scan_0042.txt", "Some notes without any keywords at all")
    out = say(client, hr["h"], "File it as a contract", [a])
    row = card(out, "result")["data"]["rows"][0]
    assert row["recognised as"] == "Contract" and row["confidence"] == "100%"


def test_missing_documents_and_the_vault(client, hr, tmp_path):
    employee(client, hr["h"], "Sara Khan", "sara@company.pk")
    employee(client, hr["h"], "Omar Farooq", "omar@company.pk", bank_account_on_file=True)
    cnic = upload(client, hr["h"], "CNIC_Sara_Khan.txt", "CNIC 42101-1234567-8 Sara Khan")
    approve(client, hr["h"], card(say(client, hr["h"], "File this in Drive", [cnic]), "approval"))
    out = say(client, hr["h"], "Which employees haven't submitted their CNIC copy?")
    t = card(out, "result")
    assert t["title"] == "Employees without their CNIC copy"
    assert [r["employee"].split(" ", 1)[1] for r in t["data"]["rows"]] == ["Omar Farooq"]
    vault = card(say(client, hr["h"], "Show everything we have for Sara Khan"), "result")
    assert vault["title"] == "Document vault: Sara Khan"
    status = {r["document"]: r["status"] for r in vault["data"]["rows"]}
    assert status["CNIC copy"] == "on file" and status["Degree / educational certificates"] == "MISSING"
    link = next(lk["url"] for lk in vault["links"] if lk["url"].startswith("/api/documents/records/"))
    assert client.get(link, headers=hr["h"]).content.startswith(b"CNIC")
    omar = card(say(client, hr["h"], "Show everything we have for Omar Farooq"), "result")
    assert {r["document"]: r["status"] for r in omar["data"]["rows"]}["Bank account details"] == "on file"


def test_vault_is_hr_only(client, fin, hr):
    employee(client, hr["h"], "Sara Khan", "sara@company.pk")
    out = say(client, fin["h"], "Show everything we have for Sara Khan")
    assert out["cards"][0]["kind"] == "denied"


def test_policy_acknowledgement_send_track_acknowledge_and_remind(client, hr, tmp_path):
    employee(client, hr["h"], "Sara Khan", "sara@company.pk")
    employee(client, hr["h"], "Omar Farooq", "omar@company.pk")
    out = say(client, hr["h"], "Send the new leave policy to everyone and track who has read it")
    assert len(card(out, "result")["data"]["rows"]) == 2
    r = outcome(approve(client, hr["h"], card(out, "approval")))
    assert r["title"] == "Leave Policy" and r["sent"] == 2 and r["total"] == 2
    mails = outbox(tmp_path)
    assert len(mails) == 2 and all("acknowledge" in m["subject"].lower() for m in mails)
    sara = next(m for m in mails if m["to"] == ["sara@company.pk"])
    link = re.search(r"/api/public/policy-ack/[\w-]+", sara["body"]).group(0)
    page = client.get(link)  # no sign-in: opened from the email
    assert page.status_code == 200 and "Leave Policy" in page.text and "I acknowledge" in page.text
    assert client.get(link + "/policy.pdf").content.startswith(b"%PDF")
    assert client.post(link, content=b"", headers={"content-type": "application/x-www-form-urlencoded"}
                       ).status_code == 400  # the box must be ticked
    done = client.post(link, content=b"confirm=yes", headers={"content-type": "application/x-www-form-urlencoded"})
    assert done.status_code == 200 and "recorded" in done.text
    st = card(say(client, hr["h"], "Who has read the leave policy?"), "result")
    assert st["body"].startswith("1 of 2 acknowledged")
    assert {r["name"]: r["status"] for r in st["data"]["rows"]} == {"Sara Khan": "acknowledged", "Omar Farooq": "waiting"}
    rem = say(client, hr["h"], st["options"][0])  # "Remind the 1 who have not acknowledged the Leave Policy"
    r2 = outcome(approve(client, hr["h"], card(rem, "approval")))
    assert r2["reminded"] == ["Omar Farooq"]
    omar = [m for m in outbox(tmp_path) if m["to"] == ["omar@company.pk"]]
    assert len(omar) == 2 and omar[-1]["subject"].startswith("Reminder")
    old = re.search(r"/api/public/policy-ack/[\w-]+", omar[0]["body"]).group(0)
    new = re.search(r"/api/public/policy-ack/[\w-]+", omar[-1]["body"]).group(0)
    assert client.get(old).status_code == 404 and client.get(new).status_code == 200  # the reminder's link replaces it
    vault = card(say(client, hr["h"], "Show everything we have for Sara Khan"), "result")
    assert {r["document"]: r["status"] for r in vault["data"]["rows"]}["Policy: Leave Policy"] == "acknowledged"


# ---------------------------------------------------------------------------- purchase requests

def test_purchase_request_budget_check_and_approval_chain(client, it, fin, fin2, admin):
    out = say(client, it["h"], "IT needs 3 monitors, about 45,000 each")
    budget = card(out, "result")
    assert "3 x monitors at PKR 45,000 each = PKR 135,000" in budget["body"] and "Within budget" in budget["body"]
    r = outcome(approve(client, it["h"], card(out, "approval")))
    pr = r["purchase_request"]
    assert pr["number"] == f"PR-{date.today().year}-0001" and pr["status"] == "submitted" and pr["chain"] == ["finance"]
    no = say(client, it["h"], f"Approve {pr['number']}")
    assert no["cards"][0]["kind"] == "denied"  # IT staff cannot approve purchases
    ok = say(client, fin["h"], f"Approve {pr['number']}")
    r = outcome(approve(client, fin["h"], card(ok, "approval")))
    assert r["purchase_request"]["status"] == "approved"
    order = say(client, fin["h"], f"Record the order for {pr['number']} from Galaxy Computers")
    r = outcome(approve(client, fin["h"], card(order, "approval")))
    assert r["purchase_request"]["status"] == "ordered" and r["purchase_request"]["vendor"] == "Galaxy Computers"
    assert r["purchase_request"]["order_ref"] == pr["number"].replace("PR-", "PO-")
    # a large request needs an administrator after Finance, and the requester never approves their own
    big = say(client, fin["h"], "IT needs 10 laptops at 300,000 each")
    assert "an administrator" in card(big, "result")["body"]
    pr2 = outcome(approve(client, fin["h"], card(big, "approval")))["purchase_request"]
    assert pr2["chain"] == ["finance", "admin"]
    own = say(client, fin["h"], f"Approve {pr2['number']}")
    assert own["cards"][0]["kind"] == "error" and "cannot approve it" in own["cards"][0]["body"]
    r = outcome(approve(client, fin2["h"], card(say(client, fin2["h"], f"Approve {pr2['number']}"), "approval")))
    assert r["purchase_request"]["status"] == "finance_approved"
    again = say(client, fin2["h"], f"Approve {pr2['number']}")
    assert again["cards"][0]["kind"] == "error" and "different person" in again["cards"][0]["body"]
    r = outcome(approve(client, admin["h"], card(say(client, admin["h"], f"Approve {pr2['number']}"), "approval")))
    assert r["purchase_request"]["status"] == "approved"
    lst = card(say(client, it["h"], "Show my purchase requests"), "result")
    assert [x["number"] for x in lst["data"]["rows"]] == [pr["number"]]  # staff see only their own


def test_a_request_over_budget_needs_an_administrator(client, it, db):
    from agentsmind.hr import service as S

    budgets = {**S.get_policy(db)["finance"]["budgets"], "IT": 100000}
    S.save_policy(db, {"finance": {"budgets": budgets}})
    out = say(client, it["h"], "IT needs 3 monitors, about 45,000 each")
    assert any("over its budget by PKR 35,000" in w for w in card(out, "result")["warnings"])
    pr = outcome(approve(client, it["h"], card(out, "approval")))["purchase_request"]
    assert pr["chain"] == ["finance", "admin"] and not pr["budget"]["within_budget"]


# ---------------------------------------------------------------------------- advances, invoices, certificates

def test_salary_advance_is_deducted_by_payroll(client, hr):
    from agentsmind.finance.service import month_add

    employee(client, hr["h"], "Bilal Ahmed", "bilal@company.pk", salary=180000)
    out = say(client, hr["h"], "Bilal wants a 60,000 advance over 6 months")
    sched = card(out, "result")["data"]["rows"]
    assert len(sched) == 6 and all(r["deduction"] == "PKR 10,000" for r in sched)
    r = outcome(approve(client, hr["h"], card(out, "approval")))
    assert r["advance"]["number"].startswith("ADV-") and r["advance"]["instalment"] == 10000
    month = month_add(f"{date.today():%Y-%m}", 1)
    run = client.get(f"/api/hr/payroll/{month}", headers=hr["h"]).json()
    line = next(ln for ln in run["lines"] if ln["name"] == "Bilal Ahmed")
    assert line["advance_deduction"] == 10000 and line["advance_refs"] == r["advance"]["number"]
    assert line["net"] == line["gross"] - line["tax"] - line["eobi"] - 10000
    after = client.get(f"/api/hr/payroll/{month_add(month, 6)}", headers=hr["h"]).json()
    assert "advance_deduction" not in next(ln for ln in after["lines"] if ln["name"] == "Bilal Ahmed")


def test_sales_tax_invoice_pdf(client, fin):
    from pypdf import PdfReader

    out = say(client, fin["h"], "Make an invoice for Bright Solutions, 200,000 plus 18% sales tax for website "
                                "development")
    rows = {r["line"]: r["amount"] for r in card(out, "result")["data"]["rows"]}
    assert rows == {"Value excluding sales tax": "PKR 200,000", "Sales tax at 18%": "PKR 36,000",
                    "Total payable": "PKR 236,000"}
    res = approve(client, fin["h"], card(out, "approval"))
    inv = outcome(res)["invoice"]
    assert inv["number"] == f"INV-{date.today().year}-0001" and inv["total"] == 236000
    pdf = client.get(inv["pdf"], headers=fin["h"])
    assert pdf.status_code == 200
    import io

    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
    for want in ("SALES TAX INVOICE", inv["number"], "Bright Solutions", "236,000.00", "Sales tax at 18%",
                 "two lakh thirty-six thousand", "Website development"):
        assert want in text, want


def test_salary_certificates_for_the_tax_year_are_made_and_emailed(client, hr, fin, tmp_path, db):
    from agentsmind.db.ops_models import TaxCertificate

    employee(client, hr["h"], "Sara Khan", "sara@company.pk", salary=150000, joining="2026-01-10")
    employee(client, hr["h"], "Omar Farooq", None, salary=300000, joining="2027-01-01")
    out = say(client, fin["h"], "Make salary certificates for all employees for tax year 2027")
    rows = {r["employee"].split(" ", 1)[1]: r for r in card(out, "result")["data"]["rows"]}
    assert rows["Sara Khan"]["months"] == 12 and rows["Sara Khan"]["salary paid"] == "PKR 1,800,000"
    assert rows["Sara Khan"]["tax deducted"] == "PKR 72,000"  # FBR slabs: 6,000 a month on 150,000
    assert rows["Omar Farooq"]["months"] == 6
    r = outcome(approve(client, fin["h"], card(out, "approval")))
    assert len(r["issued"]) == 2 and r["emailed"] == 1  # Omar has no email address
    sent = [m for m in outbox(tmp_path) if "certificate" in m["subject"]]
    assert [m["to"] for m in sent] == [["sara@company.pk"]] and "72,000.00" in sent[0]["body"]
    certs = list(db.query(TaxCertificate))
    assert {c.number for c in certs} == {"SC-2027-0001", "SC-2027-0002"}
    pdf = client.get(f"/api/finance/certificates/{certs[0].id}/pdf", headers=fin["h"])
    assert pdf.content.startswith(b"%PDF")


# ---------------------------------------------------------------------------- the Finance and Documents pages

def test_finance_page_lists_and_buttons_follow_the_same_rules(client, it, fin, fin2):
    pr = outcome(approve(client, it["h"], card(say(client, it["h"], "IT needs 3 monitors, about 45,000 each"),
                                              "approval")))["purchase_request"]
    mine = client.get("/api/finance/purchase-requests", headers=it["h"]).json()["items"]
    assert [p["number"] for p in mine] == [pr["number"]] and not mine[0]["can_decide"]
    row = client.get("/api/finance/purchase-requests", headers=fin["h"]).json()["items"][0]
    assert row["can_decide"] and row["next"] == "Finance to approve"
    no = client.post(f"/api/finance/purchase-requests/{pr['number']}/decide", headers=it["h"], json={"decision": "approve"})
    assert no.status_code == 403
    ok = client.post(f"/api/finance/purchase-requests/{pr['number']}/decide", headers=fin["h"],
                     json={"decision": "approve"}, ).json()
    assert ok["purchase_request"]["status"] == "approved"
    po = client.post(f"/api/finance/purchase-requests/{pr['number']}/order", headers=fin2["h"],
                     json={"vendor": "Galaxy Computers", "order_ref": "PO-7781"}).json()
    assert po["purchase_request"]["status"] == "ordered" and po["purchase_request"]["order_ref"] == "PO-7781"
    b = client.get("/api/finance/budgets", headers=fin["h"]).json()
    it_row = next(x for x in b["items"] if x["department"] == "IT")
    assert it_row["committed"] == 135000 and it_row["remaining_after"] == 1365000
    # a finance user raising their own request cannot approve it from the page either
    own = outcome(approve(client, fin["h"], card(say(client, fin["h"], "Finance needs 2 printers at 40,000 each"),
                                                "approval")))["purchase_request"]
    r = client.post(f"/api/finance/purchase-requests/{own['number']}/decide", headers=fin["h"], json={"decision": "approve"})
    assert r.status_code == 403 and "cannot approve" in r.text
    outcome(approve(client, fin["h"], card(say(client, fin["h"], "Make an invoice for Bright Solutions, 50,000 plus 18% "
                                                               "sales tax"), "approval")))
    inv = client.get("/api/finance/invoices", headers=fin["h"]).json()["items"]
    assert inv[0]["total"] == 59000 and client.get(inv[0]["pdf"], headers=fin["h"]).content.startswith(b"%PDF")
    assert client.get("/api/finance/invoices", headers=it["h"]).status_code == 403


def test_documents_page_lists_and_remind_button(client, hr, fin, tmp_path):
    employee(client, hr["h"], "Sara Khan", "sara@company.pk")
    employee(client, hr["h"], "Omar Farooq", "omar@company.pk")
    cnic = upload(client, hr["h"], "CNIC_Sara_Khan.txt", "CNIC 42101-1234567-8 Sara Khan")
    approve(client, hr["h"], card(say(client, hr["h"], "File this in Drive", [cnic]), "approval"))
    filed = client.get("/api/documents/records", headers=hr["h"]).json()["items"]
    assert filed[0]["type"] == "CNIC copy" and filed[0]["employee"].endswith("Sara Khan")
    assert client.get("/api/documents/records", headers=fin["h"]).status_code == 403  # employee files: HR and Documents
    miss = client.get("/api/documents/missing?doc_type=cnic", headers=hr["h"]).json()
    assert [r["employee"].split(" ", 1)[1] for r in miss["items"]] == ["Omar Farooq"] and miss["employees"] == 2
    assert client.get("/api/documents/missing", headers=fin["h"]).status_code == 403
    approve(client, hr["h"], card(say(client, hr["h"], "Send the leave policy to everyone and track who has read it"),
                                  "approval"))
    camp = client.get("/api/documents/policy-campaigns", headers=hr["h"]).json()["items"][0]
    assert camp["title"] == "Leave Policy" and camp["total"] == 2 and camp["acknowledged"] == 0
    r = client.post(f"/api/documents/policy-campaigns/{camp['id']}/remind", headers=hr["h"]).json()
    assert sorted(r["reminded"]) == ["Omar Farooq", "Sara Khan"]
    after = client.get("/api/documents/policy-campaigns", headers=hr["h"]).json()["items"][0]
    assert {x["reminders"] for x in after["rows"]} == {1}


def test_no_dont_email_show_me_here_first_redoes_the_card_without_email(client, hr, fin, tmp_path):
    """The screenshot: after the certificates card, 'No dont email show me here first' became an IT ticket."""
    employee(client, hr["h"], "Sara Khan", "sara@company.pk", salary=150000, joining="2026-01-10")
    first = say(client, fin["h"], "Make salary certificates for all employees for tax year 2027")
    old = card(first, "approval")
    assert old["data"]["arguments"]["email"] is True
    cid = first["conversation_id"]

    def say_here(text):
        r = client.post("/api/assistant/messages", headers=fin["h"], json={"text": text, "conversation_id": cid})
        assert r.status_code == 200, r.text
        return r.json()

    out = say_here("No dont email show me here first")
    assert out["planner"] == "revise" and not any(c["agent"] == "it" for c in out["cards"])
    assert out["cards"][0]["title"] == "Not emailing"
    new = card(out, "approval")
    assert new["data"]["tool"] == "finance_certificates_issue" and new["data"]["arguments"]["email"] is False
    old_now = client.get("/api/approvals", headers=fin["h"]).json()
    items = old_now["items"] if isinstance(old_now, dict) else old_now
    assert next(a for a in items if a["id"] == old["approval"]["id"])["status"] == "rejected"
    r = outcome(approve(client, fin["h"], new))
    assert r["emailed"] == 0 and not [m for m in outbox(tmp_path) if "certificate" in m["subject"]]
    later = say_here("okay now email them")
    again = card(later, "approval")
    assert again["data"]["arguments"]["email"] is True


def test_short_dont_email_with_nothing_to_change_stops(client, fin):
    out = say(client, fin["h"], "No dont email show me here first")
    assert [c["title"] for c in out["cards"]] == ["Stopped"]
