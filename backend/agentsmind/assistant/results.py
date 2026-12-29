"""Plain-language description of an executed approval, shown under the approval card."""
from __future__ import annotations

from typing import Any


def describe(tool: str, r: dict[str, Any]) -> dict[str, Any]:
    sim = bool(r.get("simulated"))
    links: list[dict[str, str]] = []
    if tool == "it_create_ticket":
        t = r.get("ticket", {})
        if r.get("confirmation_url"):
            links.append({"label": "Open the confirmation page", "url": r["confirmation_url"]})
        if r.get("tracking_url"):
            links.append({"label": "Track this ticket", "url": r["tracking_url"]})
        body = f"Ticket {t.get('number')} was {'created' if r.get('created') else 'already created earlier'}. " \
               f"{t.get('expected_response', '')}".strip()
    elif tool == "it_create_account":
        a = r.get("account", {})
        body = (f"Company account {a.get('email', '')} for {a.get('full_name', '')} "
                f"{'was created' if r.get('created') else 'already existed'} in the IT directory "
                f"({a.get('status_label') or a.get('status', '')}).")
    elif tool == "it_assign_laptop":
        a = r.get("asset", {})
        body = (f"Laptop {a.get('tag', '')} ({a.get('model', '')}) issued to {a.get('assigned_to_name', '')}."
                if r.get("assigned") else "No laptop was issued.")
    elif tool in ("calendar_create_event", "calendar_update_event"):
        e = r.get("event", {})
        verb = "created" if tool == "calendar_create_event" else "updated"
        if tool == "calendar_create_event" and not r.get("created", True):
            verb = "already created earlier"
        body = f"\"{e.get('summary')}\" was {verb}: {e.get('start')} to {e.get('end')}."
        if tool == "calendar_create_event":
            body += " Read back from the calendar: " + ("confirmed." if r.get("verified") else "NOT confirmed.")
        if e.get("meet_link"):
            links.append({"label": "Meet link", "url": e["meet_link"]})
        if e.get("html_link"):
            links.append({"label": "Open in Google Calendar", "url": e["html_link"]})
    elif tool == "calendar_cancel_event":
        body = "The event was already cancelled." if r.get("already_cancelled") else "The event was cancelled."
    elif tool == "gmail_send_email":
        body = (f"Email to {', '.join(r.get('to', []))} " +
                ("was already sent earlier; nothing was sent again." if r.get("already_sent") else "was sent.") +
                (" (Simulated: nothing was delivered.)" if sim else ""))
    elif tool == "finance_create_person":
        p = r.get("person", {})
        body = f"{p.get('full_name')} was {'added' if r.get('created') else 'already added earlier'} (record {p.get('id')})."
    elif tool == "finance_update_person":
        body = f"{r.get('full_name')}'s record was updated."
    elif tool == "finance_delete_person":
        body = f"{r.get('full_name')}'s record and {r.get('payments_deleted', 0)} payment record(s) were deleted."
    elif tool == "it_update_ticket_status":
        body = f"{r.get('number')} is now {str(r.get('status', '')).replace('_', ' ')}."
    elif tool == "it_add_comment":
        body = f"Comment added to {r.get('number')}."
    elif tool == "hr_run_workflow":
        steps = r.get("steps", [])
        failed = [s for s in steps if s.get("status") != "ok"]
        body = (f"{r.get('title') or 'HR workflow'}: {r.get('ok', 0)} of {len(steps)} step(s) done."
                + (" Failed: " + "; ".join(f"{s['title']} ({s.get('error', '')})" for s in failed) if failed else ""))
        if r.get("employee_id"):
            links.append({"label": f"Open {r.get('employee_code') or 'the employee'} in HR",
                          "url": f"/hr/employees/{r['employee_id']}"})
        for lt in (r.get("letters") or {}).values():
            links.append({"label": f"{lt['title']} (PDF)", "url": f"/api/hr/letters/{lt['id']}/pdf"})
    elif tool == "documents_file":
        files = r.get("filed", [])
        ok = [f for f in files if f.get("status") == "ok"]
        body = f"{len(ok)} of {len(files)} document(s) filed: " + "; ".join(
            f"{f['name']} -> {f['folder']}" for f in ok) + "." + ("" if len(ok) == len(files) else " Failed: " + "; ".join(
                f"{f['name']} ({f.get('error', '')})" for f in files if f.get("status") != "ok"))
        if sim:
            body += " (Simulated: filed in the sandbox Drive, data/drive_filed.)"
        links += [{"label": f"Open {f['name']} in Drive", "url": f["web_link"]} for f in ok if f.get("web_link")]
    elif tool == "documents_policy_send":
        body = (f"{r.get('title')}: sent to {r.get('sent', 0)} of {r.get('total', 0)} employee(s), each with a "
                f"personal acknowledgement link (due {r.get('due_date', '')}). Ask 'Who has read the "
                f"{r.get('title')}?' to see who has confirmed.")
        if r.get("failed"):
            body += " Not sent: " + "; ".join(r["failed"])
    elif tool == "documents_policy_remind":
        body = (f"Reminder sent to {len(r.get('reminded', []))} person(s) about the {r.get('title')}"
                + (f": {', '.join(r['reminded'])}." if r.get("reminded") else "."))
        if r.get("failed"):
            body += " Not sent: " + "; ".join(r["failed"])
    elif tool in ("finance_purchase_submit", "finance_purchase_decide", "finance_purchase_order"):
        pr = r.get("purchase_request", {})
        nxt = {"submitted": "Finance approves next.", "finance_approved": "An administrator approves next.",
               "approved": "Fully approved: Finance can now record the order.", "ordered":
               f"Order recorded (PO {pr.get('order_ref')}).", "rejected": "The request was rejected."}
        if tool == "finance_purchase_submit":
            body = f"{pr.get('number')} raised: {pr.get('quantity')} x {pr.get('item')}, PKR {pr.get('total', 0):,.0f}. "
        elif tool == "finance_purchase_decide":
            body = f"{pr.get('number')} {r.get('decision', 'decided')} at the {r.get('step', '')} step. "
        else:
            body = f"{pr.get('number')}: "
        body += nxt.get(pr.get("status", ""), "")
        if r.get("already_done"):
            body = f"{pr.get('number')} was already updated earlier; nothing changed."
    elif tool == "finance_advance_create":
        a = r.get("advance", {})
        body = (f"{a.get('number')}: PKR {a.get('amount', 0):,.0f} {a.get('kind')} for {a.get('employee')} approved. "
                f"Payroll deducts PKR {a.get('instalment', 0):,.0f} a month from {a.get('first_month')} to "
                f"{a.get('last_month')}.")
    elif tool == "finance_invoice_create":
        inv = r.get("invoice", {})
        body = (f"Tax invoice {inv.get('number')} for {inv.get('client')}: PKR {inv.get('amount', 0):,.2f} + "
                f"{inv.get('tax_rate', 0):g}% sales tax PKR {inv.get('tax', 0):,.2f} = PKR {inv.get('total', 0):,.2f}.")
        if inv.get("pdf"):
            links.append({"label": f"Invoice {inv.get('number')} (PDF)", "url": inv["pdf"]})
    elif tool == "finance_certificates_issue":
        issued = r.get("issued", [])
        body = (f"{len(issued)} salary certificate(s) for tax year {r.get('tax_year')} made; {r.get('emailed', 0)} "
                "emailed.")
        if r.get("failed"):
            body += " Not emailed: " + "; ".join(r["failed"])
        if r.get("projected"):
            body += " Some months are projected (no approved payroll run yet), as marked on the PDFs."
        links += [{"label": f"{c['employee']} ({c['number']})", "url": f"/api/finance/certificates/{c['id']}/pdf"}
                  for c in issued[:10]]
    elif tool == "payroll_enroll_employee":
        p = r.get("person", {})
        body = f"{p.get('full_name')} was {'added to' if r.get('created') else 'already on'} payroll (record {p.get('id')})."
    elif tool == "payroll_end_employment":
        body = f"{r.get('full_name')} is now inactive in payroll."
    elif tool == "payroll_record_payment":
        pm = r.get("payment") or {}
        body = (f"Payment of {pm.get('currency', '')} {pm.get('amount', '')} for {pm.get('month', '')} recorded."
                if r.get("recorded") else r.get("message") or "Payment was already recorded.")
    elif tool == "whatsapp_send":
        body = ("WhatsApp message was already sent earlier." if r.get("already_sent")
                else f"WhatsApp message to {r.get('to', '')} {r.get('status', 'queued')}.")
    elif tool == "sheets_append":
        body = ("Those rows were already added earlier." if r.get("already_done")
                else f"{r.get('appended', 0)} row(s) added to {r.get('tab', 'the sheet')}.")
    elif tool == "sheets_update_row":
        body = f"Row {r.get('updated_row')} updated."
    elif tool == "drive_upload_file":
        body = f"{r.get('name')} uploaded to Google Drive."
        if r.get("web_link"):
            links.append({"label": "Open in Drive", "url": r["web_link"]})
    else:
        body = "Done."
    return {"body": body, "links": links, "simulated": sim}
