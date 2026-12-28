"""Finance operations on the AgentsMind database.

Purchase requests   PR-2026-0001: request -> budget check -> Finance approves (never the requester) -> an admin
                    also approves above the limit or over budget -> order recorded (PO number).
Salary advances     ADV-2026-0001: approved, then repaid by equal monthly deductions that payroll applies itself.
Tax invoices        INV-2026-0001: value, sales tax and total shown separately, with the company NTN and STRN.
Salary certificates SC-2027-0001: salary paid and tax deducted in a tax year (July to June), from approved payroll
                    runs where they exist, projected from the salary on record for the other months.

Every amount is worked out here, in code, never by a language model. The executors at the end are the
in-process tools ("core" server) that run after approval.
"""
from __future__ import annotations

import calendar
import logging
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.hr_models import Employee, PayrollRun
from ..db.models import User
from ..db.ops_models import PurchaseRequest, SalaryAdvance, TaxCertificate, TaxInvoice
from ..documents.service import sub_key
from ..hr import calc
from ..hr import service as S
from ..settings import REPO_ROOT
from . import pdf

log = logging.getLogger("agentsmind.finance")
DOCS = REPO_ROOT / "data" / "finance_documents"
COMMITTED = ("approved", "ordered")
PENDING = ("submitted", "finance_approved")


def money(v: float) -> float:
    return calc.money(v)


def tax_year(d: date) -> int:
    """Pakistan's tax year is named after the June it ends in: 1 July 2026 to 30 June 2027 is tax year 2027."""
    return d.year + 1 if d.month >= 7 else d.year


def year_bounds(ty: int) -> tuple[date, date]:
    return date(ty - 1, 7, 1), date(ty, 6, 30)


def next_number(db: Session, model, prefix: str, year: int) -> str:
    stem = f"{prefix}-{year}-"
    last = db.scalar(select(func.max(model.number)).where(model.number.like(f"{stem}%")))
    n = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{stem}{n:04d}"


def fin(db: Session) -> dict[str, Any]:
    return S.get_policy(db)["finance"]


def _user(db: Session, args: dict[str, Any]) -> User:
    u = db.get(User, int(args.get("_actor") or 0))
    if u is None:
        raise RuntimeError("The approving user no longer exists.")
    return u


# ---------------------------------------------------------------------------- purchase requests

def budget_for(db: Session, department: str) -> float:
    budgets = fin(db).get("budgets") or {}
    for k, v in budgets.items():
        if k.lower() == department.lower():
            return float(v or 0)
    return 0.0


def budget_check(db: Session, department: str, total: float, exclude_id: int | None = None,
                 when: date | None = None) -> dict[str, Any]:
    ty = tax_year(when or date.today())
    a, b = year_bounds(ty)
    budget = budget_for(db, department)
    committed = pending = 0.0
    for pr in db.scalars(select(PurchaseRequest).where(func.lower(PurchaseRequest.department) == department.lower())):
        if pr.id == exclude_id or not (a <= pr.created_at.date() <= b):
            continue
        if pr.status in COMMITTED:
            committed += pr.total
        elif pr.status in PENDING:
            pending += pr.total
    remaining = budget - committed - pending - total
    return {"fiscal_year": f"July {ty - 1} to June {ty}", "budget": money(budget), "committed": money(committed),
            "pending": money(pending), "this_request": money(total), "remaining_after": money(remaining),
            "within_budget": budget > 0 and remaining >= 0, "budget_set": budget > 0}


def chain_for(db: Session, total: float, check: dict[str, Any]) -> list[str]:
    """Who must approve: Finance always; an admin as well above the limit, over budget or with no budget set."""
    limit = float(fin(db).get("admin_approval_above") or 0)
    chain = ["finance"]
    if total > limit or not check.get("within_budget"):
        chain.append("admin")
    return chain


def pr_dict(pr: PurchaseRequest) -> dict[str, Any]:
    return {"number": pr.number, "department": pr.department, "item": pr.item, "quantity": pr.quantity,
            "unit_price": pr.unit_price, "total": pr.total, "currency": pr.currency, "status": pr.status,
            "requested_by": pr.requested_by_name, "budget": pr.budget, "approvals": pr.approvals,
            "chain": pr.budget.get("chain", ["finance"]), "vendor": pr.vendor, "order_ref": pr.order_ref,
            "created": pr.created_at.date().isoformat()}


def next_step(pr: PurchaseRequest) -> str:
    """Who has to act next: finance, admin, order or none."""
    if pr.status == "submitted":
        return "finance"
    if pr.status == "finance_approved":
        return "admin"
    if pr.status == "approved":
        return "order"
    return "none"


def can_decide(pr: PurchaseRequest, user_id: int, roles: list[str] | set[str]) -> str:
    """'' when this user may approve the next step, else the reason they may not."""
    step = next_step(pr)
    if step not in ("finance", "admin"):
        return f"{pr.number} is {pr.status.replace('_', ' ')}; there is nothing to approve."
    if pr.requested_by_user_id == user_id:
        return "You raised this request, so you cannot approve it. Another person must."
    if any(a.get("user_id") == user_id and a.get("decision") == "approved" for a in pr.approvals):
        return "You already approved an earlier step; the next step needs a different person."
    roles = set(roles)
    if step == "finance" and not ({"finance", "admin"} & roles):
        return "The first approval must come from Finance."
    if step == "admin" and "admin" not in roles:
        return f"{pr.number} also needs an administrator's approval (above the limit or over budget)."
    return ""


def run_purchase_submit(db: Session, args: dict[str, Any], key: str) -> dict[str, Any]:
    actor = _user(db, args)
    pr = db.scalar(select(PurchaseRequest).where(PurchaseRequest.request_key == key))
    created = pr is None
    if pr is None:
        qty, unit = int(args["quantity"]), float(args["unit_price"])
        total = money(qty * unit)
        check = budget_check(db, args["department"], total)
        check["chain"] = chain_for(db, total, check)
        pr = PurchaseRequest(request_key=key, number=next_number(db, PurchaseRequest, "PR", date.today().year),
                             department=args["department"], item=args["item"][:300], quantity=qty, unit_price=unit,
                             total=total, justification=(args.get("justification") or "")[:2000],
                             requested_by_user_id=actor.id, requested_by_name=actor.full_name, budget=check,
                             approvals=[{"step": "requested", "by": actor.full_name, "user_id": actor.id,
                                         "decision": "submitted", "at": utcnow().isoformat(timespec="seconds")}])
        db.add(pr)
        db.commit()
    return {"purchase_request": pr_dict(pr), "created": created}


def run_purchase_decide(db: Session, args: dict[str, Any], key: str) -> dict[str, Any]:
    actor = _user(db, args)
    pr = db.scalar(select(PurchaseRequest).where(PurchaseRequest.number == args["number"]))
    if pr is None:
        raise RuntimeError(f"No purchase request {args['number']}.")
    done = next((a for a in pr.approvals if a.get("key") == key), None)
    if done:
        return {"purchase_request": pr_dict(pr), "already_done": True}
    why = can_decide(pr, actor.id, actor.role_names)
    if why:
        raise PermissionError(why)
    step = next_step(pr)
    decision = "approved" if args.get("decision", "approve") == "approve" else "rejected"
    pr.approvals = [*pr.approvals, {"step": step, "by": actor.full_name, "user_id": actor.id, "decision": decision,
                                    "note": (args.get("note") or "")[:500], "key": key,
                                    "at": utcnow().isoformat(timespec="seconds")}]
    if decision == "rejected":
        pr.status = "rejected"
    elif step == "finance":
        pr.status = "finance_approved" if "admin" in pr.budget.get("chain", []) else "approved"
    else:
        pr.status = "approved"
    db.commit()
    return {"purchase_request": pr_dict(pr), "decision": decision, "step": step}


def run_purchase_order(db: Session, args: dict[str, Any], key: str) -> dict[str, Any]:
    actor = _user(db, args)
    pr = db.scalar(select(PurchaseRequest).where(PurchaseRequest.number == args["number"]))
    if pr is None:
        raise RuntimeError(f"No purchase request {args['number']}.")
    if pr.status == "ordered":
        return {"purchase_request": pr_dict(pr), "already_done": True}
    if pr.status != "approved":
        raise PermissionError(f"{pr.number} is {pr.status.replace('_', ' ')}; it can be ordered once fully approved.")
    if not ({"finance", "admin"} & set(actor.role_names)):
        raise PermissionError("Only Finance records orders.")
    pr.vendor = (args.get("vendor") or "")[:200]
    pr.order_ref = (args.get("order_ref") or "").strip()[:100] or pr.number.replace("PR-", "PO-")
    pr.status, pr.ordered_at = "ordered", utcnow()
    pr.approvals = [*pr.approvals, {"step": "order", "by": actor.full_name, "user_id": actor.id, "decision": "ordered",
                                    "note": f"PO {pr.order_ref}" + (f", vendor {pr.vendor}" if pr.vendor else ""),
                                    "key": key, "at": utcnow().isoformat(timespec="seconds")}]
    db.commit()
    return {"purchase_request": pr_dict(pr)}


# ---------------------------------------------------------------------------- salary advances

def month_add(ym: str, n: int) -> str:
    y, m = map(int, ym.split("-"))
    m += n
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def schedule(amount: float, months: int, start: str) -> list[dict[str, Any]]:
    """Equal monthly deductions in whole rupees; the last month takes the remainder."""
    base = int(amount // months)
    out = [{"month": month_add(start, i), "amount": float(base)} for i in range(months)]
    out[-1]["amount"] = money(amount - base * (months - 1))
    return out


def gross_of(e: Employee) -> float:
    return float(e.monthly_salary or 0) + sum(float(v or 0) for v in (e.allowances or {}).values())


def advance_checks(db: Session, e: Employee, amount: float, months: int) -> list[str]:
    f = fin(db)
    warn = []
    if months > int(f.get("advance_max_months") or 12):
        warn.append(f"Repayment over {months} months is longer than the policy maximum of "
                    f"{f.get('advance_max_months')} months.")
    cap = gross_of(e) * float(f.get("advance_max_multiple_of_salary") or 2)
    if gross_of(e) and amount > cap:
        warn.append(f"The amount is more than {f.get('advance_max_multiple_of_salary')} months' gross salary "
                    f"({cap:,.0f}).")
    if not gross_of(e):
        warn.append(f"{e.full_name} has no salary on record, so payroll cannot deduct the instalments.")
    active = list(db.scalars(select(SalaryAdvance).where(SalaryAdvance.employee_id == e.id,
                                                         SalaryAdvance.status == "active")))
    if active:
        warn.append(f"{e.full_name} is still repaying {', '.join(a.number for a in active)}.")
    return warn


def run_advance(db: Session, args: dict[str, Any], key: str) -> dict[str, Any]:
    actor = _user(db, args)
    a = db.scalar(select(SalaryAdvance).where(SalaryAdvance.request_key == key))
    created = a is None
    if a is None:
        e = db.get(Employee, int(args["employee_id"]))
        if e is None:
            raise RuntimeError("That employee no longer exists.")
        amount, months = float(args["amount"]), int(args["months"])
        a = SalaryAdvance(request_key=key, number=next_number(db, SalaryAdvance, "ADV", date.today().year),
                          employee_id=e.id, kind=args.get("kind") or "advance", amount=money(amount), months=months,
                          schedule=schedule(amount, months, args["start_month"]), reason=(args.get("reason") or "")[:500],
                          approved_by_user_id=actor.id)
        db.add(a)
        db.commit()
    return {"advance": advance_dict(db, a), "created": created}


def advance_dict(db: Session, a: SalaryAdvance) -> dict[str, Any]:
    e = db.get(Employee, a.employee_id)
    recovered = sum(x["amount"] for x in a.schedule if _deducted(db, x["month"], a.employee_id))
    return {"number": a.number, "employee": e.full_name if e else "", "employee_id": a.employee_id, "kind": a.kind,
            "amount": a.amount, "months": a.months, "instalment": a.schedule[0]["amount"] if a.schedule else 0,
            "first_month": a.schedule[0]["month"] if a.schedule else "",
            "last_month": a.schedule[-1]["month"] if a.schedule else "", "schedule": a.schedule,
            "recovered": money(recovered), "outstanding": money(a.amount - recovered), "status": a.status}


def _deducted(db: Session, month: str, employee_id: int) -> bool:
    run = db.scalar(select(PayrollRun).where(PayrollRun.month == month))
    return bool(run and run.status in ("approved", "posted") and any(
        ln.get("employee_id") == employee_id and ln.get("advance_deduction") for ln in run.lines))


def apply_advances(db: Session, line: dict[str, Any], month: str) -> dict[str, Any]:
    """Called by payroll for each employee's line: the instalments due this month come off net pay."""
    due = []
    for a in db.scalars(select(SalaryAdvance).where(SalaryAdvance.employee_id == line.get("employee_id"),
                                                    SalaryAdvance.status == "active")):
        for x in a.schedule:
            if x["month"] == month:
                due.append((a.number, float(x["amount"])))
    if due:
        amount = money(sum(v for _, v in due))
        line["advance_deduction"] = amount
        line["advance_refs"] = ", ".join(n for n, _ in due)
        line["net"] = money(max(line["net"] - amount, 0.0))
    return line


def close_finished_advances(db: Session) -> None:
    """An advance whose last instalment month has been paid through payroll is complete."""
    for a in db.scalars(select(SalaryAdvance).where(SalaryAdvance.status == "active")):
        if a.schedule and _deducted(db, a.schedule[-1]["month"], a.employee_id):
            a.status = "completed"
    db.commit()


# ---------------------------------------------------------------------------- sales tax invoices

def invoice_figures(amount: float, rate: float, inclusive: bool = False) -> dict[str, float]:
    if inclusive:
        net = money(amount / (1 + rate / 100))
        return {"amount": net, "tax": money(amount - net), "total": money(amount)}
    tax = money(amount * rate / 100)
    return {"amount": money(amount), "tax": tax, "total": money(amount + tax)}


def _sentence(s: str) -> str:
    s = s.strip()
    return s[:1].upper() + s[1:]


def invoice_dict(inv: TaxInvoice) -> dict[str, Any]:
    return {"id": inv.id, "number": inv.number, "client": inv.client_name, "client_ntn": inv.client_ntn,
            "description": inv.description, "amount": inv.amount, "tax_rate": inv.tax_rate, "tax": inv.tax,
            "total": inv.total, "currency": inv.currency, "issue_date": inv.issue_date.isoformat(),
            "pdf": f"/api/finance/invoices/{inv.id}/pdf"}


def run_invoice(db: Session, args: dict[str, Any], key: str) -> dict[str, Any]:
    actor = _user(db, args)
    inv = db.scalar(select(TaxInvoice).where(TaxInvoice.request_key == key))
    created = inv is None
    if inv is None:
        pol = S.get_policy(db)
        f = pol["finance"]
        rate = float(args.get("tax_rate", f.get("sales_tax_percent", 18)))
        fig = invoice_figures(float(args["amount"]), rate, bool(args.get("inclusive")))
        today = date.today()
        inv = TaxInvoice(request_key=key, number=next_number(db, TaxInvoice, f.get("invoice_prefix") or "INV",
                                                             today.year),
                         client_name=args["client_name"][:200], client_ntn=(args.get("client_ntn") or "")[:40],
                         client_address=(args.get("client_address") or "")[:300],
                         description=_sentence(args.get("description") or "Professional services")[:500],
                         tax_rate=rate,
                         issue_date=today, created_by_user_id=actor.id, **fig)
        db.add(inv)
        db.flush()
        path = DOCS / "invoices" / f"{inv.number}.pdf"
        pdf.invoice_pdf(path, {**invoice_dict(inv), "client_name": inv.client_name,
                               "client_address": inv.client_address, "issue_date": today,
                               "due_date": today + timedelta(days=int(f.get("payment_terms_days") or 30))},
                        pol["company"], f)
        inv.pdf_path = str(path)
        db.commit()
    return {"invoice": invoice_dict(inv), "created": created}


# ---------------------------------------------------------------------------- salary certificates

def certificate_figures(db: Session, e: Employee, ty: int, today: date | None = None) -> dict[str, Any] | None:
    """Gross salary and tax for each month of the tax year the employee was employed: the approved payroll run's
    figures where one exists, otherwise worked out from the salary on record (marked projected)."""
    pol = S.get_policy(db)
    a, b = year_bounds(ty)
    start = max(a, e.joining_date or a)
    end = min(b, e.last_working_day or b)
    if start > end:
        return None
    runs = {r.month: r for r in db.scalars(select(PayrollRun).where(PayrollRun.month >= f"{a:%Y-%m}",
                                                                     PayrollRun.month <= f"{b:%Y-%m}"))}
    months = []
    y, m = start.year, start.month
    while date(y, m, 1) <= end:
        key = f"{y:04d}-{m:02d}"
        run = runs.get(key)
        line = next((ln for ln in (run.lines if run and run.status in ("approved", "posted") else [])
                     if ln.get("employee_id") == e.id), None)
        if line:
            gross, tax, basis = float(line["gross"]) - float(line.get("proration") or 0) - float(
                line.get("leave_deduction") or 0), float(line["tax"]), "payroll"
        else:
            days = calendar.monthrange(y, m)[1]
            first, last = max(date(y, m, 1), start), min(date(y, m, days), end)
            share = ((last - first).days + 1) / days
            gross = money(gross_of(e) * share)
            tax, _note = calc.monthly_tax(gross, pol)
            basis = "projected"
        months.append({"month": key, "label": date(y, m, 1).strftime("%B %Y"), "gross": money(gross),
                       "tax": money(tax), "basis": basis})
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    if not months or not any(x["gross"] for x in months):
        return None
    bases = {x["basis"] for x in months}
    return {"months": months, "salary": money(sum(x["gross"] for x in months)),
            "tax": money(sum(x["tax"] for x in months)),
            "basis": bases.pop() if len(bases) == 1 else "mixed",
            "period": f"{start.strftime('%d %B %Y')} to {end.strftime('%d %B %Y')}"}


def certificate_preview(db: Session, ty: int, employee_ids: list[int] | None = None) -> list[dict[str, Any]]:
    stmt = select(Employee).where(Employee.status.in_(("onboarding", "active", "notice", "separated")))
    if employee_ids:
        stmt = select(Employee).where(Employee.id.in_(employee_ids))
    out = []
    for e in db.scalars(stmt.order_by(Employee.code)):
        f = certificate_figures(db, e, ty)
        if f:
            out.append({"employee_id": e.id, "employee": f"{e.code} {e.full_name}", "email": e.email,
                        "salary": f["salary"], "tax": f["tax"], "months": len(f["months"]), "basis": f["basis"]})
    return out


def run_certificates(db: Session, args: dict[str, Any], key: str) -> dict[str, Any]:
    from ..agents.gateway import call_tool

    actor = _user(db, args)
    ty = int(args["tax_year"])
    pol = S.get_policy(db)
    issued, emailed, failed = [], 0, []
    for eid in args.get("employee_ids", []):
        e = db.get(Employee, int(eid))
        f = certificate_figures(db, e, ty) if e else None
        if e is None or f is None:
            continue
        c = db.scalar(select(TaxCertificate).where(TaxCertificate.employee_id == e.id, TaxCertificate.tax_year == ty))
        if c is None:
            c = TaxCertificate(number=next_number(db, TaxCertificate, "SC", ty), employee_id=e.id, tax_year=ty,
                               salary=0, tax=0, created_by_user_id=actor.id)
            db.add(c)
            db.flush()
        if not c.emailed_at:  # refresh the figures until the certificate has gone out
            c.salary, c.tax, c.months, c.basis = f["salary"], f["tax"], f["months"], f["basis"]
            path = DOCS / "certificates" / str(ty) / f"{c.number} {re.sub(r'[^A-Za-z0-9 ]', '', e.full_name)}.pdf"
            pdf.certificate_pdf(path, {"tax_year": ty, "number": c.number, "name": e.full_name, "code": e.code,
                                       "job_title": e.job_title, "department": e.department, **f},
                                pol["company"], pol["finance"])
            c.pdf_path = str(path)
            db.commit()
        row = {"employee": e.full_name, "number": c.number, "salary": c.salary, "tax": c.tax, "id": c.id,
               "emailed": bool(c.emailed_at), "basis": c.basis}
        if args.get("email") and e.email and not c.emailed_at:
            o = call_tool(db, agent="finance", tool="gmail_send_email", user=actor, direct=True,
                          request_key=sub_key(key, "certificate", e.id), summary=f"Email salary certificate to {e.full_name}",
                          args={"to": [e.email], "subject": f"Your salary and tax certificate for tax year {ty}",
                                "body": (f"Dear {e.full_name.split()[0]},\n\nAttached is your certificate of salary "
                                         f"paid and income tax deducted for tax year {ty} (1 July {ty - 1} to 30 June "
                                         f"{ty}). You can use it for your income tax return.\n\nTotal salary: PKR "
                                         f"{c.salary:,.2f}\nIncome tax deducted: PKR {c.tax:,.2f}\n\nRegards,\n"
                                         f"Finance{', ' + pol['company']['name'] if pol['company'].get('name') else ''}"),
                                "attachments": [c.pdf_path]})
            if o.status == "ok":
                c.emailed_at = utcnow()
                row["emailed"] = True
                emailed += 1
            else:
                failed.append(f"{e.full_name}: {o.error or o.status}")
            db.commit()
        issued.append(row)
    return {"tax_year": ty, "issued": issued, "emailed": emailed, "failed": failed,
            "projected": any(r["basis"] != "payroll" for r in issued)}


def certificate_path(db: Session, cid: int) -> Path | None:
    c = db.get(TaxCertificate, cid)
    return Path(c.pdf_path) if c and c.pdf_path else None
