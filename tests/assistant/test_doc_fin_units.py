"""Units behind the document and finance operations: document recognition, routing, amounts in words,
sales tax, repayment schedules, the tax year and the purchase approval chain."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from agentsmind.assistant import orchestrator as O
from agentsmind.assistant.agents import doc_ops, fin_ops
from agentsmind.documents.classify import classify, folder_for
from agentsmind.finance import service as F
from agentsmind.finance.pdf import words


@pytest.mark.parametrize("name,text,kind", [
    ("bill.txt", "TAX INVOICE Invoice No 12 Bill to ACME Subtotal 100 Sales tax 18 Amount due", "invoice"),
    ("Ali_Raza_resume.pdf", "Ali Raza\nWork experience\nEducation\nSkills: Python", "cv"),
    ("agreement.docx", "EMPLOYMENT AGREEMENT between the parties. Termination. Governing law.", "contract"),
    ("offer.pdf", "We are pleased to offer you the position of Developer. Terms of employment...", "offer_letter"),
    ("Leave_Policy.md", "This policy applies to all employees. Purpose. Scope.", "policy"),
    ("scan.jpg", "NADRA Computerized National Identity Card 42101-1234567-8", "cnic"),
    ("BSCS_degree.pdf", "Bachelor of Science in Computer Science, transcript", "degree"),
    ("hbl.pdf", "Account title: Sara Khan IBAN PK36HABB0000001234567890", "bank"),
])
def test_documents_are_recognised(name, text, kind):
    g = classify(name, text)
    assert g.type == kind and g.confidence >= 0.45 and g.reason


def test_unknown_files_are_low_confidence_and_people_are_found():
    assert classify("x.txt", "hello world").confidence < 0.5
    g = classify("CNIC_front.jpg", "Identity card of Sara Khan 42101-1234567-8", ["Sara Khan", "Omar Farooq"])
    assert g.person == "Sara Khan"
    assert classify("cv.txt", "Bilal Ahmed\nResume\nSkills").person == "Bilal Ahmed"  # a CV's own heading
    folders = {"cnic": "HR/Employee Documents/{name}", "other": "Unsorted"}
    assert folder_for("cnic", "Sara Khan", folders) == "HR/Employee Documents/Sara Khan"
    assert folder_for("cnic", "", folders) == "HR/Employee Documents/Unassigned"
    assert folder_for("weird", "", folders) == "Unsorted"


@pytest.mark.parametrize("text,agent", [
    ("IT needs 3 monitors, about 45,000 each", "finance"),
    ("Bilal wants a 60,000 advance over 6 months", "finance"),
    ("Make an invoice for Client X, 200,000 plus 18% sales tax", "finance"),
    ("Make salary certificates for all employees for tax year 2027", "finance"),
    ("Approve PR-2026-0001", "finance"),
    ("Which employees haven't submitted their CNIC copy?", "documents"),
    ("Show everything we have for Sara Khan", "documents"),
    ("Send the new leave policy to everyone and track who has read it", "documents"),
    ("Who has read the leave policy?", "documents"),
    ("Remind the rest about the leave policy", "documents"),
    # unchanged behaviour
    ("I want casual leave from 2 November 2026 to 3 November 2026 for a family event", "hr"),
    ("What is the total monthly payroll?", "finance"),
    ("Summarize the leave policy", "documents"),
])
def test_routing(text, agent):
    assert O.plan(text)[0].agent == agent


def test_leave_and_meetings_are_not_purchases():
    assert fin_ops.intent_of("I want casual leave from 2 November 2026 to 3 November 2026") is None
    assert fin_ops.intent_of("We need 2 interviews next week with 3 candidates") is None
    assert doc_ops.intent_of("Summarize the leave policy", False) is None


def test_purchase_parsing():
    p = fin_ops.parse_purchase("We need 10 office chairs for the new joiners, 250,000 in total", ("hr",))
    assert (p["department"], p["item"], p["quantity"], p["unit_price"]) == ("HR", "office chairs", 10, 25000)
    p = fin_ops.parse_purchase("Please buy 2 laptops at 1.5 lakh each for Engineering", ("employee",))
    assert (p["department"], p["quantity"], p["unit_price"], p["justification"]) == ("Engineering", 2, 150000, "")


def test_amount_in_words_pakistani_style():
    assert words(236000) == "Rupees two lakh thirty-six thousand only"
    assert words(12500000.5) == "Rupees one crore twenty-five lakh and fifty paisa only"


def test_sales_tax_exclusive_and_inclusive():
    assert F.invoice_figures(200000, 18) == {"amount": 200000, "tax": 36000, "total": 236000}
    assert F.invoice_figures(236000, 18, inclusive=True) == {"amount": 200000, "tax": 36000, "total": 236000}


def test_repayment_schedule_and_tax_year():
    s = F.schedule(100000, 3, "2026-11")
    assert [x["month"] for x in s] == ["2026-11", "2026-12", "2027-01"]
    assert [x["amount"] for x in s] == [33333, 33333, 33334] and sum(x["amount"] for x in s) == 100000
    assert F.tax_year(date(2026, 7, 1)) == 2027 and F.tax_year(date(2027, 6, 30)) == 2027
    assert F.tax_year(date(2026, 6, 30)) == 2026


def test_approval_chain_rules():
    pr = SimpleNamespace(status="submitted", requested_by_user_id=1, approvals=[], number="PR-2026-0001",
                         budget={"chain": ["finance", "admin"]})
    assert "cannot approve" in F.can_decide(pr, 1, {"finance"})  # never your own request
    assert "Finance" in F.can_decide(pr, 2, {"it"})
    assert F.can_decide(pr, 2, {"finance"}) == ""
    pr.status = "finance_approved"
    pr.approvals = [{"user_id": 2, "decision": "approved"}]
    assert "different person" in F.can_decide(pr, 2, {"finance", "admin"})
    assert "administrator" in F.can_decide(pr, 3, {"finance"})
    assert F.can_decide(pr, 3, {"admin"}) == ""
    pr.status = "ordered"
    assert "nothing to approve" in F.can_decide(pr, 3, {"admin"})


def test_sandbox_drive_files_a_copy_and_never_overwrites(tmp_path, monkeypatch):
    import sys

    from bhelpers_path import ROOT  # noqa: F401  (puts the repo on sys.path)

    sys.path.insert(0, str(ROOT))
    monkeypatch.setenv("WORKSPACE_DATA_DIR", str(tmp_path))
    from mcp_servers.workspace_mcp import backends as b

    a, c = tmp_path / "a.txt", tmp_path / "c.txt"
    a.write_text("first")
    c.write_text("second")
    r1 = b.sandbox_save(a, "Finance/Invoices", "inv.txt")
    r2 = b.sandbox_save(a, "Finance/Invoices", "inv.txt")  # same file again: same place
    r3 = b.sandbox_save(c, "Finance/Invoices", "inv.txt")  # a different file with the same name: kept apart
    assert r1 == r2 and r1["path"] == "Finance/Invoices/inv.txt" and r3["path"] == "Finance/Invoices/inv (2).txt"
    with pytest.raises(b.WorkspaceError):
        b.sandbox_save(a, "../..", "x.txt")
    assert b.clean_folder("HR/../Employee Documents/Sara <Khan>") == ["HR", "Employee Documents", "Sara Khan"]
