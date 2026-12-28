"""Finance operations for the Finance agent: purchase requests (with the budget check and approval chain),
salary advances and loans, sales tax invoices, and year-end salary (tax) certificates.

Amounts are parsed and calculated in code (finance/service.py). Anything that records, issues or emails is a
proposal the user approves first.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from sqlalchemy import select

from ...db.ops_models import PurchaseRequest
from ...documents import service as D
from ...finance import service as F
from ..base import AgentError, Ctx, Proposal
from ..cards import Card, Detail

AGENT = "finance"
PR_NO = re.compile(r"\bPR-\d{4}-\d{4}\b", re.I)
AMOUNT = re.compile(r"(?<![\w.%-])(?:(?:rs\.?|pkr)\s*)?(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
                    r"(k|thousand|lakh|lac|lacs|lakhs|crore|m|million)?(?![\w%])", re.I)
MULT = {"k": 1e3, "thousand": 1e3, "lakh": 1e5, "lac": 1e5, "lacs": 1e5, "lakhs": 1e5, "crore": 1e7, "m": 1e6,
        "million": 1e6}
DEPARTMENTS = ("IT", "HR", "Finance", "Engineering", "Operations", "Sales", "Marketing", "Administration", "Admin")
ROLE_DEPT = {"it": "IT", "hr": "HR", "finance": "Finance"}

PURCHASE_RE = re.compile(r"\bpurchase request\b|\b(?:needs?|wants?|requires?|requests?|buy|purchase|procure|order)\b"
                         r"[\s\S]{0,40}?\b\d+\s+[a-z]", re.I)
DECIDE_RE = re.compile(r"\b(approve|reject|decline|deny)\b[\s\S]{0,40}\b(PR-\d{4}-\d{4}|purchase request)", re.I)
ORDER_RE = re.compile(r"\b(order(?:ed)?|place(?:d)? the order|record(?:ed)? the order|purchase order|PO)\b"
                      r"[\s\S]{0,60}PR-\d{4}-\d{4}|PR-\d{4}-\d{4}[\s\S]{0,40}\b(ordered|order placed|PO)\b", re.I)
LIST_RE = re.compile(r"\b(show|list|pending|waiting|status|open|my)\b[\s\S]{0,30}\bpurchase requests?\b|"
                     r"\bpurchase requests?\b[\s\S]{0,20}\b(pending|waiting|status|list)\b", re.I)
ADVANCE_RE = re.compile(r"\b(salary advance|advance|loan)\b(?! (?:policy|polic))", re.I)
INVOICE_RE = re.compile(r"\b(make|create|issue|generate|raise|prepare|draft|bill)\b[\s\S]{0,30}\b(?:an? |the )?"
                        r"(?:sales tax |gst |tax )?invoice\b", re.I)
CERT_RE = re.compile(r"\b(salary|tax|withholding|tax deduction) certificates?\b|\bcertificates? of salary\b", re.I)


def amounts(text: str) -> list[float]:
    out = []
    for m in AMOUNT.finditer(text):
        v = float(m.group(1).replace(",", "")) * MULT.get((m.group(2) or "").lower(), 1)
        out.append(v)
    return out


STAFF_INTENTS = ("purchase", "purchase_list")  # what any member of staff may ask the Finance agent
HR_INTENTS = ("advance", "certificates")  # payroll-linked work HR shares with Finance
NOT_ITEMS = re.compile(r"(january|february|march|april|may|june|july|august|september|october|november|december|"
                       r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|days?|weeks?|months?|years?|hours?|am|pm|"
                       r"k|thousand|lakh|lac|crore|%|percent|employees?|people|staff|candidates?)\b", re.I)


def intent_of(text: str) -> str | None:
    if CERT_RE.search(text):
        return "certificates"
    if ORDER_RE.search(text) and not re.search(r"\b(approve|reject)\b", text, re.I):
        return "purchase_order"
    if DECIDE_RE.search(text):
        return "purchase_decide"
    if LIST_RE.search(text):
        return "purchase_list"
    if INVOICE_RE.search(text) and amounts(text):
        return "invoice"
    if ADVANCE_RE.search(text) and any(v >= 1000 for v in amounts(text)):
        return "advance"
    if PURCHASE_RE.search(text) and not re.search(r"\b(leave|holiday|vacation|meeting|interview)\b", text, re.I):
        p = parse_purchase(text, ())
        if p["item"] and p["quantity"] and (p["unit_price"] or re.search(r"\bpurchase request\b", text, re.I)):
            return "purchase"
    return None


def owns(text: str) -> bool:
    return intent_of(text) is not None


def _db(ctx: Ctx):
    db = getattr(ctx, "db", None)
    if db is None:
        raise AgentError("Finance records are not available here.")
    return db


def _need(ctx: Ctx, roles: tuple[str, ...], what: str) -> None:
    if not ctx.user.has(*roles):
        raise AgentError(f"Only {' or '.join(r.upper() if r in ('hr', 'it') else r.title() for r in roles)} can "
                         f"{what}.")


def _table(title: str, rows: list[dict[str, Any]], columns: list[str], body: str = "", **kw) -> Card:
    return Card(kind="result", agent=AGENT, title=title, body=body, data={"columns": columns, "rows": rows}, **kw)


def pkr(v: float) -> str:
    return f"PKR {v:,.0f}" if float(v).is_integer() else f"PKR {v:,.2f}"


def handle(ctx: Ctx, intent: str, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    return {"purchase": purchase, "purchase_decide": purchase_decide, "purchase_order": purchase_order,
            "purchase_list": purchase_list, "advance": advance, "invoice": invoice,
            "certificates": certificates}[intent](ctx, text, slots)


# ---------------------------------------------------------------------------- purchase requests

ITEM_RE = re.compile(r"\b(\d{1,4})\s*(?:x\s+|nos?\.?\s+|units? of\s+|pcs?\.?\s+)?([a-z][a-z0-9 \-/\"']{1,50}?)"
                     r"(?=\s*(?:,|;|\.|$|\b(?:at|for|about|around|approx\w*|costing|each|@|of|worth|priced|which)\b))",
                     re.I)


def parse_purchase(text: str, roles: list[str] | tuple[str, ...]) -> dict[str, Any]:
    dept = next((d for d in DEPARTMENTS if re.search(rf"\b{d}\b", text)), None)
    if dept == "Admin":
        dept = "Administration"
    if not dept:
        dept = next((ROLE_DEPT[r] for r in roles if r in ROLE_DEPT), None)
    item = qty = None
    for m in ITEM_RE.finditer(text):
        q = int(m.group(1))
        if q <= 0 or q > 5000 or NOT_ITEMS.match(m.group(2)):
            continue
        qty, item = q, m.group(2).strip(" -")
        break
    vals = [v for v in amounts(text) if v >= 100 and v != qty]
    unit = None
    if vals:
        v = max(vals)
        each = re.search(r"\b(each|per (?:piece|unit|item)|apiece|a piece|@)\b", text, re.I)
        total = re.search(r"\b(total|in all|altogether|overall|for all)\b", text, re.I)
        unit = v / qty if (qty and total and not each) else v
    why = re.search(r"\b(?:for|because|since|so that)\s+(?!about|around|approx)([a-z][^.;,]{5,200})", text, re.I)
    reason = why.group(1).strip() if why else ""
    if reason.lower() in {d.lower() for d in DEPARTMENTS} or reason.lower().startswith(("each", "all", "the price")):
        reason = ""
    return {"department": dept, "item": item, "quantity": qty, "unit_price": round(unit, 2) if unit else None,
            "justification": reason}


def purchase(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    db = _db(ctx)
    p = parse_purchase(f"{text} {slots.get('pr_detail') or ''}", ctx.user.roles)
    missing = [k for k in ("item", "quantity", "unit_price", "department") if not p.get(k)]
    if missing:
        ask = {"item": "what to buy", "quantity": "how many", "unit_price": "the price of each",
               "department": "which department it is for"}
        return {"question": "For the purchase request I still need " + ", ".join(ask[m] for m in missing) +
                            ". For example: 'IT needs 3 monitors, about 45,000 each'.", "ask": "pr_detail",
                "slots": {**slots, "pr_detail": ""}}
    total = F.money(p["quantity"] * p["unit_price"])
    check = F.budget_check(db, p["department"], total)
    chain = F.chain_for(db, total, check)
    limit = float(F.fin(db).get("admin_approval_above") or 0)
    rows = [{"item": k, "amount": v} for k, v in (
        ("Budget for the year", pkr(check["budget"]) if check["budget_set"] else "not set"),
        ("Already approved or ordered", pkr(check["committed"])), ("Waiting for approval", pkr(check["pending"])),
        ("This request", pkr(total)), ("Left after this request", pkr(check["remaining_after"])))]
    warnings = []
    if not check["budget_set"]:
        warnings.append(f"No {p['department']} purchase budget is set (HR > Settings > Finance), so an administrator "
                        "must approve as well.")
    elif not check["within_budget"]:
        warnings.append(f"This takes {p['department']} over its budget by {pkr(-check['remaining_after'])}; an "
                        "administrator must approve as well.")
    if total > limit and check["within_budget"]:
        warnings.append(f"Above {pkr(limit)}, so an administrator approves after Finance.")
    who = "Finance" + (", then an administrator" if "admin" in chain else "")
    summary = (f"Purchase request: {p['quantity']} x {p['item']} at {pkr(p['unit_price'])} each = {pkr(total)} "
               f"({p['department']})")
    card = _table(f"Budget check: {p['department']}, {check['fiscal_year']}", rows, ["item", "amount"],
                  f"{p['quantity']} x {p['item']} at {pkr(p['unit_price'])} each = {pkr(total)}. "
                  f"{'Within budget.' if check['within_budget'] else 'Over budget or no budget set.'} Approval: {who}. "
                  "You cannot approve your own request.", warnings=warnings)
    return {"cards": [card], "proposals": [Proposal(
        tool="finance_purchase_submit",
        args={**{k: p[k] for k in ("department", "item", "quantity", "unit_price", "justification")},
              "_actor": ctx.user.id},
        summary=summary, details=[Detail("Approval chain", who), Detail("Reason", p["justification"] or "-")],
        warnings=warnings)]}


def _pr(ctx: Ctx, text: str) -> PurchaseRequest:
    db = _db(ctx)
    m = PR_NO.search(text)
    if m:
        pr = db.scalar(select(PurchaseRequest).where(PurchaseRequest.number == m.group(0).upper()))
        if pr is None:
            raise AgentError(f"There is no purchase request {m.group(0).upper()}.")
        return pr
    mine = [pr for pr in db.scalars(select(PurchaseRequest).where(PurchaseRequest.status.in_(F.PENDING)))
            if not F.can_decide(pr, ctx.user.id, ctx.user.roles)]
    if len(mine) == 1:
        return mine[0]
    raise AgentError("Which purchase request? Give its number, for example 'Approve PR-2026-0001'. "
                     "'Show pending purchase requests' lists them.")


def purchase_decide(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    pr = _pr(ctx, text)
    why = F.can_decide(pr, ctx.user.id, ctx.user.roles)
    if why:
        raise AgentError(why)
    approve = not re.search(r"\b(reject|decline|deny)\b", text, re.I)
    step = F.next_step(pr)
    note = re.search(r"\b(?:because|reason|note)[:\s]+(.{3,300})", text, re.I)
    verb = "Approve" if approve else "Reject"
    then = ("This completes the approval; Finance can then record the order." if step == "admin" or
            "admin" not in pr.budget.get("chain", []) else "An administrator approves next.")
    hist = "; ".join(f"{a['decision']} by {a['by']}" for a in pr.approvals)
    return {"cards": [], "proposals": [Proposal(
        tool="finance_purchase_decide",
        args={"number": pr.number, "decision": "approve" if approve else "reject",
              "note": note.group(1) if note else "", "_actor": ctx.user.id},
        summary=f"{verb} {pr.number} ({step} step): {pr.quantity} x {pr.item}, {pkr(pr.total)}, {pr.department}",
        details=[Detail("Requested by", pr.requested_by_name), Detail("History", hist),
                 Detail("Budget left after", pkr(pr.budget.get("remaining_after", 0))),
                 Detail("Next", then if approve else "The request is closed.")])]}


def purchase_order(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    _need(ctx, ("finance",), "record purchase orders")
    pr = _pr(ctx, text)
    if pr.status != "approved":
        raise AgentError(f"{pr.number} is {pr.status.replace('_', ' ')}; record the order once it is fully approved.")
    vendor = re.search(r"\b(?:from|with|vendor|supplier)\s+([A-Z][\w&.\- ]{1,60}?)(?=[,.;]|\s+(?:PO|for|at|on)\b|$)",
                       text)
    po = re.search(r"\bPO[\s#:-]*([A-Z0-9][\w-]{2,30})", text)
    ref = po.group(1) if po and not po.group(1).upper().startswith("PR-") else ""
    return {"cards": [], "proposals": [Proposal(
        tool="finance_purchase_order",
        args={"number": pr.number, "vendor": vendor.group(1).strip() if vendor else "", "order_ref": ref,
              "_actor": ctx.user.id},
        summary=f"Record the order for {pr.number}: {pr.quantity} x {pr.item}, {pkr(pr.total)}",
        details=[Detail("Vendor", vendor.group(1).strip() if vendor else "not given"),
                 Detail("Purchase order", ref or pr.number.replace("PR-", "PO-"))])]}


def purchase_list(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    db = _db(ctx)
    stmt = select(PurchaseRequest).order_by(PurchaseRequest.id.desc()).limit(50)
    if not ctx.user.has("finance"):
        stmt = stmt.where(PurchaseRequest.requested_by_user_id == ctx.user.id)
    if re.search(r"\b(pending|waiting|open)\b", text, re.I):
        stmt = stmt.where(PurchaseRequest.status.in_((*F.PENDING, "approved")))
    prs = list(db.scalars(stmt))
    if not prs:
        return {"cards": [Card(kind="text", agent=AGENT, title="No purchase requests",
                               body="There are no purchase requests to show.")]}
    nxt = {"finance": "Finance to approve", "admin": "administrator to approve", "order": "order to be recorded",
           "none": "-"}
    rows = [{"number": p.number, "department": p.department, "item": f"{p.quantity} x {p.item}", "total": pkr(p.total),
             "requested by": p.requested_by_name, "status": p.status.replace("_", " "), "next": nxt[F.next_step(p)]}
            for p in prs]
    opts = [f"Approve {p.number}" for p in prs if not F.can_decide(p, ctx.user.id, ctx.user.roles)][:3]
    return {"cards": [_table("Purchase requests", rows, ["number", "department", "item", "total", "requested by",
                                                          "status", "next"], f"{len(rows)} request(s).",
                             options=opts)]}


# ---------------------------------------------------------------------------- salary advances

def advance(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    _need(ctx, ("hr", "finance"), "approve salary advances and loans")
    db = _db(ctx)
    choice = slots.get("adv_person") or ""
    people = D.match_employees(db, f"{text} {choice}")
    if not people:
        raise AgentError("Whose advance? Name the employee, for example 'Bilal Ahmed wants a 60,000 advance over 6 "
                         "months'.")
    if len(people) > 1:
        return {"question": "Which employee do you mean?", "ask": "adv_person",
                "options": [f"{e.full_name} ({e.code}, {e.department or 'no department'})" for e in people[:6]],
                "slots": {**slots, "adv_person": ""}}
    e = people[0]
    full = f"{text} {slots.get('adv_detail') or ''}"
    m = re.search(r"\b(\d{1,2})\s*(?:months?|monthly instal?ments?|instal?ments?)\b", full, re.I)
    months = int(m.group(1)) if m else 0
    vals = [v for v in amounts(full) if v >= 1000]
    if not vals or not months:
        if slots.get("adv_detail"):
            raise AgentError("Give the amount and the months together, for example: "
                             f"'{e.full_name.split()[0]} wants a 60,000 advance over 6 months'.")
        return {"question": f"How much is {e.full_name}'s advance, and over how many months? For example: "
                            "'60,000 over 6 months'.", "ask": "adv_detail",
                "slots": {**slots, "adv_detail": "", "adv_person": e.full_name}}
    amount = max(vals)
    kind = "loan" if re.search(r"\bloan\b", text, re.I) else "advance"
    today = date.today()
    start = F.month_add(f"{today:%Y-%m}", 1)
    sm = re.search(r"\bfrom (january|february|march|april|may|june|july|august|september|october|november|december)\b",
                   text, re.I)
    if sm:
        mi = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
              "november", "december"].index(sm.group(1).lower()) + 1
        y = today.year if mi > today.month else today.year + 1
        start = f"{y:04d}-{mi:02d}"
    sched = F.schedule(amount, months, start)
    warnings = F.advance_checks(db, e, amount, months)
    rows = [{"month": date(int(x["month"][:4]), int(x["month"][5:]), 1).strftime("%B %Y"), "deduction": pkr(x["amount"])}
            for x in sched]
    gross = F.gross_of(e)
    body = (f"{pkr(amount)} {kind} for {e.full_name} ({e.code}), repaid in {months} monthly instalment(s) of "
            f"{pkr(sched[0]['amount'])} from {rows[0]['month']}. Payroll deducts each instalment automatically."
            + (f" That is {sched[0]['amount'] / gross:.0%} of the gross monthly salary of {pkr(gross)}." if gross
               else ""))
    reason = re.search(r"\b(?:for|because)\s+([a-z][^.;]{3,200})", text, re.I)
    return {"cards": [_table(f"Repayment schedule: {e.full_name}", rows, ["month", "deduction"], body,
                             warnings=warnings)],
            "proposals": [Proposal(
                tool="finance_advance_create",
                args={"employee_id": e.id, "amount": amount, "months": months, "start_month": start, "kind": kind,
                      "reason": reason.group(1).strip() if reason else "", "_actor": ctx.user.id},
                summary=f"Approve a {pkr(amount)} salary {kind} for {e.full_name} over {months} months",
                details=[Detail("Monthly deduction", pkr(sched[0]["amount"])),
                         Detail("First and last deduction", f"{rows[0]['month']} to {rows[-1]['month']}")],
                warnings=warnings)]}


# ---------------------------------------------------------------------------- sales tax invoices

def invoice(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    _need(ctx, ("finance",), "issue tax invoices")
    db = _db(ctx)
    f = F.fin(db)
    client = re.search(r"\b(?:for|to)\s+(?:client\s+|customer\s+)?([A-Z][\w&.'\- ]{0,60}?)(?=\s*(?:,|;|\(|\bfor\b|"
                       r"\bof\b|\bworth\b|\bamounting\b|\bntn\b|\bpkr\b|\brs\b|\d|$))", text)
    rate_m = re.search(r"(\d{1,2}(?:\.\d+)?)\s*%", text)
    rate = float(rate_m.group(1)) if rate_m else float(f.get("sales_tax_percent") or 18)
    vals = [v for v in amounts(text) if v >= 1 and v != rate]
    if not client or not vals:
        return {"question": "Who is the invoice for, and the amount before tax? For example: 'Make an invoice for "
                            "Bright Solutions, 200,000 plus 18% sales tax for website development'."}
    inclusive = bool(re.search(r"\b(inclusive|including (?:sales )?tax|incl\.? tax|tax included)\b", text, re.I))
    fig = F.invoice_figures(max(vals), rate, inclusive)
    ntn = re.search(r"\bNTN[:\s#]*([\d-]{7,15})", text, re.I)
    desc = re.search(r"\b(?:for|against)\s+((?!client\b)[a-z][a-z0-9 ,&'/-]{3,120}?)(?=[.;]|$)", text.split(
        client.group(1), 1)[-1], re.I)
    warnings = []
    if not f.get("company_ntn") or not f.get("company_strn"):
        warnings.append("The company's NTN and STRN are not set (HR > Settings > Finance); the PDF is marked as a "
                        "draft until they are.")
    if not ntn:
        warnings.append("The client's NTN was not given; add 'NTN 1234567-8' to the request to print it.")
    rows = [{"line": "Value excluding sales tax", "amount": pkr(fig["amount"])},
            {"line": f"Sales tax at {rate:g}%", "amount": pkr(fig["tax"])},
            {"line": "Total payable", "amount": pkr(fig["total"])}]
    name = client.group(1).strip()
    return {"cards": [_table(f"Tax invoice for {name}", rows, ["line", "amount"],
                             "The invoice number is given when you approve. "
                             + ("The amount you gave includes tax." if inclusive else ""), warnings=warnings)],
            "proposals": [Proposal(
                tool="finance_invoice_create",
                args={"client_name": name, "client_ntn": ntn.group(1) if ntn else "", "amount": max(vals),
                      "tax_rate": rate, "inclusive": inclusive,
                      "description": desc.group(1).strip() if desc else "Professional services", "_actor": ctx.user.id},
                summary=f"Issue a sales tax invoice to {name}: {pkr(fig['amount'])} + {rate:g}% tax = "
                        f"{pkr(fig['total'])}",
                details=[Detail("Description", desc.group(1).strip() if desc else "Professional services")],
                warnings=warnings)]}


# ---------------------------------------------------------------------------- salary certificates

def certificates(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    _need(ctx, ("hr", "finance"), "issue salary certificates")
    db = _db(ctx)
    m = re.search(r"\b(?:tax year|ty|fy|year)\s*(20\d\d)\b|\b(20\d\d)\s*[-/]\s*(?:20)?(\d\d)\b", text, re.I)
    if m and m.group(1):
        ty = int(m.group(1))
    elif m:
        ty = int(m.group(2)) + 1
    else:
        ty = F.tax_year(date.today()) - (1 if date.today().month < 7 else 0)
    ids = None
    if not re.search(r"\b(all|every|everyone|each)\b", text, re.I):
        people = D.match_employees(db, text)
        ids = [e.id for e in people] or None
    rows = F.certificate_preview(db, ty, ids)
    if not rows:
        raise AgentError(f"Nobody was employed with a salary on record in tax year {ty} (1 July {ty - 1} to 30 June "
                         f"{ty}).")
    send = not re.search(r"\b(don'?t|do not|without) (?:e-?mail|send)", text, re.I)
    no_email = [r["employee"] for r in rows if not r["email"]]
    warnings = []
    projected = [r for r in rows if r["basis"] != "payroll"]
    if projected:
        warnings.append(f"{len(projected)} certificate(s) include months with no approved payroll run yet; those "
                        "months are projected from the salary on record and marked as such on the PDF.")
    if no_email and send:
        warnings.append(f"No email address for: {', '.join(no_email)}. Their certificates are made but not sent.")
    table = [{"employee": r["employee"], "salary paid": pkr(r["salary"]), "tax deducted": pkr(r["tax"]),
              "months": r["months"], "basis": r["basis"]} for r in rows]
    return {"cards": [_table(f"Salary certificates, tax year {ty}", table,
                             ["employee", "salary paid", "tax deducted", "months", "basis"],
                             f"One PDF per employee (1 July {ty - 1} to 30 June {ty})"
                             + (", emailed to each after you approve." if send else ", not emailed."),
                             warnings=warnings)],
            "proposals": [Proposal(
                tool="finance_certificates_issue",
                args={"tax_year": ty, "employee_ids": [r["employee_id"] for r in rows], "email": send,
                      "_actor": ctx.user.id},
                summary=f"Issue {len(rows)} salary certificate(s) for tax year {ty}" + (" and email them" if send
                                                                                        else ""),
                details=[Detail("Total salary", pkr(sum(r["salary"] for r in rows))),
                         Detail("Total tax deducted", pkr(sum(r["tax"] for r in rows)))], warnings=warnings)]}
