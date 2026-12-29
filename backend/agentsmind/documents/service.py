"""Document operations on the AgentsMind database: what is on each employee's file, what is missing, the
employee document vault, and policy acknowledgement campaigns.

The executors at the end are the in-process tools ("core" server) run after the user approves:
documents_file (auto-filing), documents_policy_send and documents_policy_remind.
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.hr_models import Employee, HRLetter
from ..db.models import Candidate, CVRecord, User
from ..db.ops_models import EmployeeDocument, PolicyAck, PolicyCampaign
from ..hr import letters
from ..hr import service as S

log = logging.getLogger("agentsmind.documents")

ACTIVE = ("onboarding", "active", "notice")
# HR compliance checklist items that prove a document is on file
FROM_CHECKLIST = {"cnic_copy": "cnic", "education_verified": "degree", "experience_verified": "experience",
                  "contract_signed": "contract"}
SYNONYMS = {
    "cnic": ("cnic", "id card", "identity card", "national id", "nic"),
    "degree": ("degree", "degrees", "educational", "education", "transcript", "certificates", "academic"),
    "experience": ("experience letter", "experience letters", "experience certificate", "relieving letter"),
    "photo": ("photo", "photograph", "picture"),
    "bank": ("bank", "iban", "account details"),
    "contract": ("contract", "agreement"),
    "cv": ("cv", "resume"),
    "offer_letter": ("offer letter",),
}


def doc_type_in(text: str) -> str | None:
    t = text.lower()
    for kind, words in SYNONYMS.items():
        if any(re.search(rf"\b{re.escape(w)}\b", t) for w in words):
            return kind
    return None


def required(db: Session) -> list[dict[str, str]]:
    return list(S.get_policy(db)["documents"]["required"])


def active_employees(db: Session) -> list[Employee]:
    return list(db.scalars(select(Employee).where(Employee.status.in_(ACTIVE)).order_by(Employee.full_name)))


def match_employees(db: Session, text: str) -> list[Employee]:
    """Employees named in the text: a full-name match wins; otherwise everyone whose first or last name appears
    (several when the name is shared, so the caller can ask which one)."""
    t = text.lower()
    full, partial = [], []
    for e in db.scalars(select(Employee).where(Employee.status != "rejected").order_by(Employee.id.desc())):
        name = e.full_name.lower()
        if re.search(rf"\b{re.escape(name)}\b", t):
            full.append(e)
            continue
        parts = [p for p in name.split() if len(p) > 2]
        if any(re.search(rf"\b{re.escape(p)}\b", t) for p in parts):
            partial.append(e)
    if full:
        return full[:1] if len({e.full_name for e in full}) == 1 else full
    return partial


def find_employee(db: Session, text: str) -> Employee | None:
    m = match_employees(db, text)
    return m[0] if len(m) == 1 else None


def on_file(db: Session, e: Employee) -> dict[str, list[dict[str, Any]]]:
    """Evidence for each document type: filed documents, completed HR checklist items, bank details flag."""
    out: dict[str, list[dict[str, Any]]] = {}
    for d in db.scalars(select(EmployeeDocument).where(EmployeeDocument.employee_id == e.id)
                        .order_by(EmployeeDocument.id)):
        out.setdefault(d.doc_type, []).append({"title": d.title or d.original_name, "source": "filed",
                                               "when": d.created_at.date().isoformat(), "id": d.id,
                                               "path": d.drive_path, "link": d.web_link})
    for t in S.tasks_for(db, e.id, "compliance"):
        kind = FROM_CHECKLIST.get(t.key)
        if kind and t.status == "done":
            out.setdefault(kind, []).append({"title": t.title, "source": "HR checklist",
                                             "when": (t.updated_at.date().isoformat() if t.updated_at else "")})
    if e.bank_account_on_file:
        out.setdefault("bank", []).append({"title": "Bank account details", "source": "employee record", "when": ""})
    return out


def missing(db: Session, doc_type: str | None = None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Active employees missing one document type (or any required document). Returns (rows, required list)."""
    req = required(db)
    wanted = [r for r in req if r["type"] == doc_type] if doc_type else req
    if doc_type and not wanted:
        wanted = [{"type": doc_type, "title": doc_type.replace("_", " ").title()}]
    rows = []
    today = date.today()
    for e in active_employees(db):
        have = on_file(db, e)
        miss = [r["title"] for r in wanted if not have.get(r["type"])]
        if miss:
            days = (today - e.joining_date).days if e.joining_date else None
            rows.append({"employee": f"{e.code} {e.full_name}", "department": e.department or "",
                         "email": e.email, "missing": ", ".join(miss), "count": len(miss),
                         "joined": e.joining_date.isoformat() if e.joining_date else "",
                         "days_since_joining": days if days is not None and days >= 0 else "", "employee_id": e.id})
    rows.sort(key=lambda r: (-r["count"], r["employee"]))
    return rows, wanted


def vault(db: Session, e: Employee) -> dict[str, Any]:
    """Everything AgentsMind holds for one employee, grouped, with what is still missing."""
    have = on_file(db, e)
    items: list[dict[str, Any]] = []
    for r in required(db):
        ev = have.get(r["type"], [])
        items.append({"document": r["title"], "status": "on file" if ev else "MISSING",
                      "source": "; ".join(f"{x['source']} {x['when']}".strip() for x in ev[:2]),
                      "link": next((f"/api/documents/records/{x['id']}/file" for x in ev if x.get("id")), "")})
    extra_types = {k for k in have if k not in {r["type"] for r in required(db)}}
    for k in sorted(extra_types):
        for x in have[k]:
            items.append({"document": x["title"], "status": "on file", "source": f"{x['source']} {x['when']}".strip(),
                          "link": f"/api/documents/records/{x['id']}/file" if x.get("id") else ""})
    cv = None
    if e.candidate_id:
        cand = db.get(Candidate, e.candidate_id)
        rec = db.scalar(select(CVRecord).where(CVRecord.candidate_id == e.candidate_id).order_by(CVRecord.id.desc()))
        if cand is not None:
            cv = {"document": "CV (recruitment record)", "status": "on file",
                  "source": f"screened, score {rec.rubric_score}" if rec else "candidate record", "link": ""}
    if cv and not have.get("cv"):
        items.insert(0, cv)
    for lt in db.scalars(select(HRLetter).where(HRLetter.employee_id == e.id).order_by(HRLetter.id)):
        items.append({"document": lt.title, "status": lt.status, "source": f"HR letter {lt.created_at.date()}",
                      "link": f"/api/hr/letters/{lt.id}/pdf" if lt.pdf_path else ""})
    acks = []
    if e.email:
        for a, c in db.execute(select(PolicyAck, PolicyCampaign).join(PolicyCampaign)
                               .where(PolicyAck.email == e.email.lower()).order_by(PolicyCampaign.id)):
            acks.append({"document": f"Policy: {c.title}",
                         "status": "acknowledged" if a.acknowledged_at else "not acknowledged yet",
                         "source": (f"acknowledged {a.acknowledged_at.date()}" if a.acknowledged_at else
                                    f"sent {a.sent_at.date() if a.sent_at else ''}"), "link": ""})
    items += acks
    miss = [i["document"] for i in items if i["status"] == "MISSING"]
    return {"employee": e, "items": items, "missing": miss}


# ---------------------------------------------------------------------------- policy acknowledgement

def sub_key(base: str, *parts: object) -> str:
    """A short, unique idempotency key for one step of an approved action (the gateway keeps 64 characters)."""
    return hashlib.sha256("|".join([base, *map(str, parts)]).encode()).hexdigest()[:24]


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def ack_url(token: str) -> str:
    from ..settings import get_settings

    return f"{get_settings().app_public_url.rstrip('/')}/api/public/policy-ack/{token}"


def find_campaign(db: Session, text: str) -> PolicyCampaign | None:
    words = {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 3} - {
        "policy", "read", "acknowledged", "acknowledge", "remind", "reminder", "reminders", "track", "status",
        "send", "everyone", "rest", "those", "haven", "have", "with", "which", "show", "about", "that", "employees"}
    rows = list(db.scalars(select(PolicyCampaign).order_by(PolicyCampaign.id.desc())))
    if not rows:
        return None
    scored = [(len(words & set(re.findall(r"[a-z]+", c.title.lower()))), -i, c) for i, c in enumerate(rows)]
    best = max(scored, key=lambda x: (x[0], x[1]))
    return best[2] if best[0] or not words else rows[0]


def campaign_rows(db: Session, c: PolicyCampaign) -> list[dict[str, Any]]:
    out = []
    for a in db.scalars(select(PolicyAck).where(PolicyAck.campaign_id == c.id).order_by(PolicyAck.name)):
        out.append({"name": a.name, "email": a.email,
                    "status": "acknowledged" if a.acknowledged_at else ("not sent" if not a.sent_at else "waiting"),
                    "acknowledged": a.acknowledged_at.strftime("%d %b %Y %H:%M") if a.acknowledged_at else "",
                    "reminders": a.reminders, "sent": a.sent_at.strftime("%d %b %Y") if a.sent_at else ""})
    return out


def acknowledge(db: Session, token: str, ip: str = "") -> tuple[PolicyAck | None, PolicyCampaign | None, bool]:
    """Record an acknowledgement. Returns (ack, campaign, already_acknowledged)."""
    a = db.scalar(select(PolicyAck).where(PolicyAck.token_hash == _hash(token)))
    if a is None:
        return None, None, False
    c = db.get(PolicyCampaign, a.campaign_id)
    if a.acknowledged_at:
        return a, c, True
    a.acknowledged_at, a.ack_ip = utcnow(), ip[:64]
    db.commit()
    return a, c, False


def lookup(db: Session, token: str) -> tuple[PolicyAck | None, PolicyCampaign | None]:
    a = db.scalar(select(PolicyAck).where(PolicyAck.token_hash == _hash(token)))
    return a, (db.get(PolicyCampaign, a.campaign_id) if a else None)


def _policy_email(name: str, title: str, url: str, due: date | None, company: str, reminder: bool) -> str:
    first = name.split()[0] if name else "colleague"
    lines = [f"Dear {first},", ""]
    if reminder:
        lines += [f"This is a reminder: we have not yet received your acknowledgement of the {title}."]
    else:
        lines += [f"Please read the {title}, attached to this email as a PDF."]
    lines += ["", "When you have read it, confirm with one click here:", url, ""]
    if due:
        lines += [f"Please confirm by {due.strftime('%d %B %Y')}.", ""]
    lines += ["If you have questions about the policy, reply to this email.", "", "Regards,",
              f"Human Resources{', ' + company if company else ''}"]
    return "\n".join(lines)


# ---------------------------------------------------------------------------- executors (core tools)

def _actor(db: Session, args: dict[str, Any]) -> User:
    u = db.get(User, int(args.get("_actor") or 0))
    if u is None:
        raise RuntimeError("The approving user no longer exists.")
    return u


def run_file(db: Session, args: dict[str, Any], key: str) -> dict[str, Any]:
    """Auto-filing: each file goes into its Drive folder; files about an employee go on their record."""
    from ..agents.gateway import call_tool

    actor = _actor(db, args)
    results = []
    for i, f in enumerate(args.get("files", [])):
        entry = {"name": f["name"], "type": f["type"], "folder": f["folder"], "status": "ok", "error": ""}
        try:
            o = call_tool(db, agent="documents", tool="drive_save_file", user=actor, direct=True,
                          request_key=sub_key(key, "file", i), summary=f"File {f['name']} in {f['folder']}",
                          args={"path": f["path"], "folder": f["folder"], "name": f["name"]})
            if o.status != "ok":
                raise RuntimeError(o.error or o.status)
            r = o.result
            entry.update(path=r.get("path", ""), web_link=r.get("web_link") or "", simulated=r.get("simulated"))
            exists = db.scalar(select(EmployeeDocument).where(EmployeeDocument.drive_file_id == r["id"]))
            if exists is None:
                db.add(EmployeeDocument(employee_id=f.get("employee_id"), person_name=f.get("person", ""),
                                        doc_type=f["type"], title=f.get("title") or f["name"], folder=f["folder"],
                                        drive_file_id=r["id"], drive_path=r.get("path", ""),
                                        web_link=r.get("web_link") or "", original_name=f["name"], source="upload",
                                        confidence=float(f.get("confidence") or 1), filed_by_user_id=actor.id))
                db.commit()
        except Exception as exc:  # noqa: BLE001 - one file failing must not stop the rest
            db.rollback()
            entry.update(status="failed", error=str(exc)[:300])
        results.append(entry)
    ok = sum(1 for r in results if r["status"] == "ok")
    return {"filed": results, "ok": ok, "failed": len(results) - ok,
            "simulated": any(r.get("simulated") for r in results)}


def run_policy_send(db: Session, args: dict[str, Any], key: str) -> dict[str, Any]:
    """Send a policy to staff with a personal acknowledgement link each, and track it. The emails go out as HR's
    (policy acknowledgement is an HR process; the Documents agent itself cannot send email)."""
    from ..agents.gateway import call_tool

    actor = _actor(db, args)
    pol = S.get_policy(db)
    c = db.scalar(select(PolicyCampaign).where(PolicyCampaign.request_key == key))
    if c is None:
        o = call_tool(db, agent="documents", tool="drive_read_file", user=actor, args={"file_id": args["file_id"]})
        if o.status != "ok":
            raise RuntimeError(o.error or "The policy could not be read from Drive.")
        text = o.result["text"]
        title = args.get("title") or o.result["file"]["name"]
        doc = letters.from_text("policy", text, default_title=title)
        _docx, pdf = letters.out_paths(doc, "Policies", f"{letters._slug(title)}-{key[-8:]}")
        letters.render_pdf(doc, pol["company"], pdf, ref=f"Policy: {title}")
        c = PolicyCampaign(request_key=key, title=title, drive_file_id=args["file_id"],
                           drive_path=o.result["file"].get("path") or "", pdf_path=str(pdf),
                           due_date=date.today() + timedelta(days=int(args.get("due_days") or 7)),
                           created_by_user_id=actor.id)
        db.add(c)
        db.flush()
        for r in args.get("recipients", []):
            db.add(PolicyAck(campaign_id=c.id, employee_id=r.get("employee_id"), name=r["name"],
                             email=r["email"].lower(), token_hash=_hash(secrets.token_urlsafe(24))))
        db.commit()
    sent, failed = 0, []
    company = pol["company"].get("name", "")
    for a in db.scalars(select(PolicyAck).where(PolicyAck.campaign_id == c.id).order_by(PolicyAck.id)):
        if a.sent_at:
            sent += 1
            continue
        token = secrets.token_urlsafe(24)  # a fresh link for each send; only its hash is kept
        a.token_hash = _hash(token)
        db.commit()
        o = call_tool(db, agent="hr", tool="gmail_send_email", user=actor, direct=True,
                      request_key=sub_key(key, "ack", a.id), summary=f"Send {c.title} to {a.name}",
                      args={"to": [a.email], "subject": f"Please read and acknowledge: {c.title}",
                            "body": _policy_email(a.name, c.title, ack_url(token), c.due_date, company, False),
                            "attachments": [c.pdf_path]})
        if o.status == "ok":
            a.sent_at = utcnow()
            sent += 1
        else:
            failed.append(f"{a.name}: {o.error or o.status}")
        db.commit()
    total = db.query(PolicyAck).filter(PolicyAck.campaign_id == c.id).count()
    return {"campaign_id": c.id, "title": c.title, "sent": sent, "total": total, "failed": failed,
            "due_date": c.due_date.isoformat() if c.due_date else ""}


def run_policy_remind(db: Session, args: dict[str, Any], key: str) -> dict[str, Any]:
    """Remind everyone who has not acknowledged yet (one new link each)."""
    from ..agents.gateway import call_tool

    actor = _actor(db, args)
    c = db.get(PolicyCampaign, int(args["campaign_id"]))
    if c is None:
        raise RuntimeError("That policy campaign no longer exists.")
    company = S.get_policy(db)["company"].get("name", "")
    reminded, failed = [], []
    for a in db.scalars(select(PolicyAck).where(PolicyAck.campaign_id == c.id, PolicyAck.acknowledged_at.is_(None))):
        token = secrets.token_urlsafe(24)
        o = call_tool(db, agent="hr", tool="gmail_send_email", user=actor, direct=True,
                      request_key=sub_key(key, "remind", a.id), summary=f"Remind {a.name} about {c.title}",
                      args={"to": [a.email], "subject": f"Reminder: please acknowledge {c.title}",
                            "body": _policy_email(a.name, c.title, ack_url(token), c.due_date, company, True),
                            "attachments": [c.pdf_path] if c.pdf_path else []})
        if o.status == "ok":
            if not (o.result or {}).get("already_sent"):
                a.token_hash = _hash(token)
                a.reminders += 1
                a.last_reminded_at = utcnow()
                a.sent_at = a.sent_at or utcnow()
            reminded.append(a.name)
        else:
            failed.append(f"{a.name}: {o.error or o.status}")
        db.commit()
    return {"campaign_id": c.id, "title": c.title, "reminded": reminded, "failed": failed}
