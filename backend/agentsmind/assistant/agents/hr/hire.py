"""Hire and onboard: one connected HR job across several departments, with a person in the loop.

"Select 2 Python developers from the candidate pool and complete their onboarding end to end ..."

1. Shortlist the best candidates for the role from the recruitment records (screened CVs; the CVs
   are screened first when there are no records yet). Candidates flagged for human review are left out.
2. The user confirms the selection, or picks other people (buttons).
3. The user gives the offer terms (gross monthly salary and joining date for each).
4. One approval card per person runs the whole onboarding: employee record, checklists, company account
   and email ID, laptop from IT inventory, offer letter and contract filled from the Drive templates,
   policies from Drive, onboarding email with everything attached, IT ticket for the mailbox, payroll,
   induction meetings. The card shows the pay breakdown (basic, allowances, FBR tax, net).
5. "Show the onboarding summary" reports the people, pay, laptops, documents sent and what is still pending.

Each stage keeps its state in the conversation's slots, so nothing is lost between messages, and
nothing changes until the user approves.
"""
from __future__ import annotations

import re
import uuid
from datetime import date
from typing import Any

from sqlalchemy import func, select

from ...base import AgentError, Ctx
from ...cards import Card, Detail
from . import parse as P
from .handlers import S, actor, calc, company_warnings, db_of, policy_of, table, today, workflow_proposal, workflows

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                "ten": 10, "a": 1, "an": 1}
DEV_WORDS = ("developer", "engineer", "programmer", "architect", "tester", "scientist")


def wants_hire_onboard(text: str) -> bool:
    """A request to choose candidates and onboard them in one go."""
    t = text.lower()
    return bool(re.search(r"\b(select|shortlist|pick|choose|hire|recruit)\b[\s\S]{0,300}\bonboard(?:ing)?\b", t))


def hire_count(text: str) -> int:
    m = re.search(r"\b(select|shortlist|pick|choose|hire|recruit)\s+(?:the\s+)?(?:top\s+|best\s+)?(\d{1,2}|"
                  + "|".join(NUMBER_WORDS) + r")\b", text, re.I)
    if not m:
        return 1
    v = m.group(2).lower()
    return max(1, min(int(v) if v.isdigit() else NUMBER_WORDS[v], 10))


def _role(text: str) -> str:
    from .handlers import _role_only

    return _role_only(re.split(r"[.\n]", text, maxsplit=1)[0]) or _role_only(text)


def _is_dev(role: str) -> bool:
    return any(w in role.lower() for w in DEV_WORDS)


# ---------------------------------------------------------------------------- recruitment records

def shortlist(ctx: Ctx, role: str, n: int) -> list[dict[str, Any]]:
    """The best `n` candidates for the role from the recruitment records (latest screening score), leaving out
    anyone flagged for human review, already hired or rejected."""
    from ....db.models import Candidate, CVRecord

    db = db_of(ctx)
    words = [w for w in re.findall(r"[a-z]+", role.lower()) if w not in ("developer", "developers")] or [role.lower()]
    rows = []
    for c in db.scalars(select(Candidate).where(Candidate.stage.notin_(("hired", "rejected", "withdrawn")))):
        if not all(w in (c.job_title or "").lower() for w in words):
            continue
        cv = db.scalar(select(CVRecord).where(CVRecord.candidate_id == c.id).order_by(CVRecord.id.desc()).limit(1))
        if cv is None or cv.needs_human_review or not c.email:
            continue
        rows.append({"id": c.id, "name": c.full_name, "email": c.email.lower(), "phone": c.phone or "",
                     "score": cv.rubric_score or 0, "matched": ", ".join((cv.matched_skills or [])[:6]),
                     "source": c.source or ""})
    seen: set[str] = set()
    out = []
    for r in sorted(rows, key=lambda x: (-x["score"], x["name"])):
        if r["email"] in seen:  # the same person screened for two roles
            continue
        seen.add(r["email"])
        out.append(r)
    return out[:n] if n else out


def _pool(ctx: Ctx, role: str) -> list[dict[str, Any]]:
    return shortlist(ctx, role, 0)


# ---------------------------------------------------------------------------- offer terms

AMOUNT_RE = re.compile(r"(?:rs\.?|pkr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lac|lacs)?\b", re.I)


def _amount(seg: str) -> float | None:
    for m in AMOUNT_RE.finditer(seg):
        v = P.to_amount(m.group(0).strip())
        if v and v >= 10000:
            return v
    return None


def _date(seg: str, today_: date) -> date | None:
    m = re.search(r"\b(?:joining|join|joins|from|starting|starts|start|on)\s+(.+?)(?=[,;]|\s+(?:with|salary|at|and)\b|$)",
                  seg, re.I)
    for phrase in ([m.group(1)] if m else []) + [seg]:
        d = P.to_date(phrase.strip(" ."), today_)
        if d:
            return d
    return None


def parse_terms(reply: str, people: list[dict[str, Any]], today_: date) -> dict[int, dict[str, Any]]:
    """Salary and joining date for each person. A reply that names nobody applies to everyone
    ('200,000 each, joining 4 January')."""
    segs = [s for s in re.split(r"[;\n]|\.\s+(?=[A-Z])", reply) if s.strip()]
    out: dict[int, dict[str, Any]] = {}
    named = False
    for p in people:
        first = p["name"].split()[0].lower()
        mine = [s for s in segs if re.search(rf"\b{re.escape(first)}\b", s, re.I)]
        if mine:
            named = True
            seg = " ".join(mine)
            out[p["id"]] = {"salary": _amount(re.sub(re.escape(p["name"]), " ", seg, flags=re.I)),
                            "joining_date": _date(seg, today_)}
    if not named:
        common = {"salary": _amount(reply), "joining_date": _date(reply, today_)}
        out = {p["id"]: dict(common) for p in people}
    return out


def _terms_question(people: list[dict[str, Any]], missing: list[str] | None = None) -> str:
    names = " and ".join(p["name"] for p in people)
    first = people[0]["name"].split()[0]
    q = (f"What are the offer terms for {names}? Give each person's gross monthly salary and joining date, for "
         f"example: '{first} 250,000 joining 4 January"
         + (f"; {people[1]['name'].split()[0]} 180,000 joining 11 January'" if len(people) > 1 else "'")
         + " (or '200,000 each, joining 4 January').")
    if missing:
        q = f"I still need: {'; '.join(missing)}. " + q
    return q


# ---------------------------------------------------------------------------- the conversation

def h_hire_onboard(ctx: Ctx, txt: str, slots: dict[str, Any]) -> dict[str, Any]:
    hire: dict[str, Any] = dict(slots.get("hire") or {})
    reply = str(slots.get("hire_reply") or "").strip()
    stage = hire.get("stage", "")
    if not stage:
        return _start(ctx, txt)
    if stage in ("confirm", "pick"):
        return _confirm(ctx, hire, reply)
    if stage == "terms":
        return _terms(ctx, hire, reply)
    raise AgentError("This hiring conversation has finished. Start a new request.")


def _ask(question: str, hire: dict[str, Any], options: list[str] | None = None,
         cards: list[Card] | None = None) -> dict[str, Any]:
    return {"question": question, "options": options or [], "cards": cards or [], "ask": "hire_reply",
            "slots": {"hire": hire, "hire_reply": ""}}


def _shortlist_card(role: str, people: list[dict[str, Any]], note: str = "") -> Card:
    rows = [{"rank": i, "candidate": p["name"], "email": p["email"], "score": p["score"], "matched skills": p["matched"]}
            for i, p in enumerate(people, 1)]
    return table(f"Shortlist: {role}", rows, ["rank", "candidate", "email", "score", "matched skills"],
                 f"Top {len(people)} from the recruitment records, ranked by screening score. Candidates flagged "
                 "for human review are not shortlisted." + (f" {note}" if note else ""))


def _confirm_question(hire: dict[str, Any]) -> dict[str, Any]:
    people = hire["people"]
    names = " and ".join(p["name"] for p in people)
    hire["stage"] = "confirm"
    return _ask(f"Shall I onboard {names} as {hire['role']}? Confirm the selection, or choose other candidates.",
                hire, [f"Confirm {names}", "Choose different candidates"], [_shortlist_card(hire["role"], people)])


def _start(ctx: Ctx, txt: str) -> dict[str, Any]:
    role = _role(txt)
    if not role:
        return {"question": "For which role should I select candidates? For example: 'Select 2 Python developers "
                            "and onboard them'."}
    n = hire_count(txt)
    people = shortlist(ctx, role, n)
    note = ""
    if len(people) < n:  # no (or too few) records yet: screen the CVs first, then shortlist again
        from .handlers import h_screen

        try:
            h_screen(ctx, f"Screen CVs for the {role} role", {"job_title": role})
            note = "The CVs were screened just now because there were not enough recruitment records."
        except AgentError:
            pass
        people = shortlist(ctx, role, n)
    if not people:
        raise AgentError(f"There are no suitable {role} candidates in the recruitment records. Screen CVs first "
                         f"(for example: 'Screen CVs for the {role} role').")
    hire = {"role": role, "count": n, "people": people, "department": "Engineering" if _is_dev(role) else "",
            "developer": _is_dev(role), "batch": uuid.uuid4().hex[:8]}
    out = _confirm_question(hire)
    if len(people) < n:
        out["question"] = (f"Only {len(people)} suitable candidate(s) found for {n} place(s). " + out["question"])
    if note:
        out["cards"][0].body += f" {note}"
    return out


def _confirm(ctx: Ctx, hire: dict[str, Any], reply: str) -> dict[str, Any]:
    r = reply.lower()
    if hire.get("stage") == "confirm" and re.match(r"^\s*(confirm|yes|ok|okay|approve|go ahead|proceed|correct)\b", r):
        hire["stage"] = "terms"
        return _ask(_terms_question(hire["people"]), hire)
    pool = _pool(ctx, hire["role"])
    if hire.get("stage") == "confirm" and ("different" in r or "other" in r or "change" in r) and not any(
            p["name"].split()[0].lower() in r for p in pool):
        hire["stage"] = "pick"
        return _ask(f"Which candidates should I onboard? Type their names. In the pool for {hire['role']}: "
                    + ", ".join(f"{p['name']} (score {p['score']})" for p in pool[:10]) + ".", hire,
                    cards=[_shortlist_card(hire["role"], pool[:10])])
    chosen = [p for p in pool if re.search(rf"\b{re.escape(p['name'].split()[0])}\b", reply, re.I)]
    if not chosen:
        return _ask("I could not match those names to the candidate pool. Type the names exactly as shown, or "
                    "confirm the shortlist.", hire, [f"Confirm {' and '.join(p['name'] for p in hire['people'])}"])
    hire["people"] = chosen
    return _confirm_question(hire)


def _terms(ctx: Ctx, hire: dict[str, Any], reply: str) -> dict[str, Any]:
    people = hire["people"]
    terms = parse_terms(reply, people, today(ctx))
    missing = []
    for p in people:
        t = terms.get(p["id"]) or {}
        need = [w for w, k in (("salary", "salary"), ("joining date", "joining_date")) if not t.get(k)]
        if need:
            missing.append(f"{' and '.join(need)} for {p['name']}")
    if missing:
        return _ask(_terms_question(people, missing), hire)
    return _proposals(ctx, hire, terms)


def _proposals(ctx: Ctx, hire: dict[str, Any], terms: dict[int, dict[str, Any]]) -> dict[str, Any]:
    db = db_of(ctx)
    pol = S.get_policy(db)
    domain = workflows.company_domain(pol)
    u = actor(ctx)
    proposals, rows = [], []
    warnings = company_warnings(db)
    if domain == "agentsmind.example.com":
        warnings.append("No company email or website in HR > Settings, so company email IDs use "
                        "agentsmind.example.com. Add the company email there to use your own domain.")
    for p in hire["people"]:
        t = terms[p["id"]]
        gross = float(t["salary"])
        pay = calc.pay_breakdown(gross, pol)
        emp = {"full_name": p["name"], "email": p["email"], "phone": p.get("phone", ""), "job_title": hire["role"],
               "department": hire.get("department") or "", "joining_date": t["joining_date"].isoformat(),
               "monthly_salary": gross, "employment_type": "permanent", "location": pol["company"].get("city") or
               "Karachi", "notes": f"Hire batch {hire['batch']} ({hire['role']})"}
        options = {"company_account": True, "laptop": True, "drive_documents": True,
                   "profile": "developer" if hire.get("developer") else "standard", "pay": pay, "domain": domain,
                   "whatsapp": False}
        steps = workflows.onboarding_steps(db, emp, tz=ctx.tz, options=options, existing_id=None,
                                           requester=(u.full_name, u.email))
        prop = workflow_proposal(ctx, workflow="hire_onboarding", candidate_id=p["id"],
                                 title=f"Onboard {p['name']} ({hire['role']}, joining {emp['joining_date']})",
                                 steps=steps, warnings=[pay["eobi_note"]] if pay["eobi_note"] else [])
        prop.details.insert(0, Detail("Monthly pay", workflows.pay_text(pay)))
        proposals.append(prop)
        al = pay["allowances"]
        rows.append({"developer": p["name"], "joining": emp["joining_date"], "gross": pay["gross"],
                     "basic": pay["basic"], "house rent": al.get("house_rent", 0), "utilities": al.get("utilities", 0),
                     "income tax": pay["monthly_tax"], "net pay": pay["net"],
                     "company email": workflows.suggest_email(p["name"], domain)})
    names = " and ".join(p["name"] for p in hire["people"])
    plan = table("Onboarding plan", rows, ["developer", "joining", "gross", "basic", "house rent", "utilities",
                                           "income tax", "net pay", "company email"],
                 f"One approval card per person below. Each one creates the employee record, the company account and "
                 f"email ID, issues a {'developer ' if hire.get('developer') else ''}laptop from IT inventory, fills "
                 "the offer letter and contract from the Drive templates, attaches the policies from Drive, sends the "
                 "onboarding email with the joining date and instructions, asks IT to create the mailbox, sets up "
                 "payroll and books the induction. Income tax uses the FBR salaried slabs "
                 f"({pol['payroll'].get('tax_year', '')}). Nothing happens until you approve. After approving, ask "
                 "for the onboarding summary.", warnings=warnings,
                 options=[f"Show the onboarding summary for {names}"])
    hire["stage"] = "proposed"
    return {"cards": [plan], "proposals": proposals}


# ---------------------------------------------------------------------------- the summary

def h_onboarding_summary(ctx: Ctx, txt: str, slots: dict[str, Any]) -> dict[str, Any]:
    """The people onboarded together, their pay, laptops, company accounts, documents sent and what is pending."""
    from ....db.hr_models import Employee, HRLetter, HRTask
    from ....db.models import Approval

    db = db_of(ctx)
    pol = policy_of(ctx)
    emps = [e for e in db.scalars(select(Employee).order_by(Employee.id.desc()).limit(200))
            if re.search(rf"\b{re.escape(e.full_name)}\b", txt, re.I)]
    if not emps:  # the latest hire batch
        latest = db.scalar(select(Employee).where(Employee.notes.like("Hire batch %")).order_by(Employee.id.desc()))
        if latest is not None:
            tag = latest.notes.split(" (")[0]
            emps = list(db.scalars(select(Employee).where(Employee.notes.like(f"{tag}%")).order_by(Employee.id)))
    names_asked = [n for n in re.findall(r"\b([A-Z][a-z]+ [A-Z][a-z]+)\b", txt) if n not in {e.full_name for e in emps}]
    waiting = []
    for a in db.scalars(select(Approval).where(Approval.status == "pending", Approval.tool == "hr_run_workflow",
                                               Approval.requested_by_user_id == ctx.user.id)):
        title = (a.arguments or {}).get("title", "")
        if (a.arguments or {}).get("workflow") == "hire_onboarding" and (
                not names_asked or any(n in title for n in names_asked)):
            waiting.append(title)
    if not emps and not waiting:
        raise AgentError("I found no onboarding to summarise. Approve the onboarding cards first, or name the people.")
    rows, pending = [], []
    for e in emps:
        pay = calc.pay_breakdown(e.monthly_salary, pol) if e.monthly_salary else None
        laptop = account = None
        r = ctx.read("hr", "it_list_assets", {"assigned_to_email": e.email}) if e.email else None
        if r is not None and r.ok and (r.data or {}).get("items"):
            a = r.data["items"][0]
            laptop = f"{a['tag']} {a['model']}"
        r = ctx.read("hr", "it_list_accounts", {"query": e.email}) if e.email else None
        if r is not None and r.ok and (r.data or {}).get("items"):
            account = r.data["items"][0]
        letters_ = list(db.scalars(select(HRLetter).where(HRLetter.employee_id == e.id).order_by(HRLetter.id)))
        sent = [lt for lt in letters_ if lt.status == "sent"]
        policies = next((lt.fields.get("policies") for lt in letters_ if (lt.fields or {}).get("policies")), [])
        docs = ", ".join([lt.title.split(":")[0] for lt in sent] + list(policies)) or "none sent yet"
        rows.append({"employee": f"{e.code} {e.full_name}", "joining": e.joining_date.isoformat() if e.joining_date
                     else "", "gross": pay["gross"] if pay else "", "income tax": pay["monthly_tax"] if pay else "",
                     "net pay": pay["net"] if pay else "", "company email": account["email"] if account else "not set up",
                     "laptop": laptop or "not issued", "documents sent": docs})
        failed = list(db.scalars(select(HRTask).where(HRTask.employee_id == e.id, HRTask.status == "failed")))
        for t in failed:
            pending.append(f"{e.full_name}: {t.title} failed ({(t.result or {}).get('error', '')[:120]})")
        if account and account.get("status") == "mailbox_pending":
            pending.append(f"{e.full_name}: IT to create the mailbox {account['email']} in Google Workspace "
                           "(ticket raised)")
        if not laptop:
            pending.append(f"{e.full_name}: no laptop issued yet")
        if not sent:
            pending.append(f"{e.full_name}: onboarding email not sent yet")
        todo = db.scalar(select(func.count(HRTask.id)).where(HRTask.employee_id == e.id, HRTask.status == "pending",
                                                             HRTask.process == "compliance"))
        if todo:
            pending.append(f"{e.full_name}: {todo} compliance item(s) to collect (CNIC copy, degrees, EOBI and so on)")
    pending += [f"Waiting for your approval: {w}" for w in waiting]
    if pay_note := calc.pay_breakdown(1, pol)["eobi_note"]:
        pending.append(pay_note)
    body = ("Pending:\n" + "\n".join(f"- {x}" for x in pending)) if pending else "Nothing is pending."
    return {"cards": [table("Onboarding summary", rows, ["employee", "joining", "gross", "income tax", "net pay",
                                                         "company email", "laptop", "documents sent"], body)]}
