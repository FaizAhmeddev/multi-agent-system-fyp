"""Document operations for the Documents agent: auto-filing uploads, the missing documents check, the employee
document vault, and policy acknowledgement (send, track, remind).

Read-only answers come back as cards straight away; anything that files, sends or emails is a proposal that
the user approves first.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select

from ...documents import classify as C
from ...documents import service as D
from ..base import AgentError, Ctx, Proposal
from ..cards import Card, Detail

AGENT = "documents"
DOC_NOUNS = r"(cnic|id card|identity card|documents?|degrees?|certificates?|transcripts?|photos?|photographs?|" \
            r"bank details|experience letters?|contracts?|papers)"
FILE_RE = re.compile(r"\b(auto-?file|file (?:this|these|them|it|the (?:attached|uploaded))|organi[sz]e (?:this|these|"
                     r"them)|put (?:this|these|them|it) in the right (?:folder|place)|save (?:this|these|them|it) "
                     r"(?:to|in) (?:the )?drive|where (?:should|does) (?:this|it) go|sort (?:this|these) (?:into|in))\b",
                     re.I)
MISSING_RE = re.compile(rf"\b(haven'?t|have not|has not|hasn'?t|not (?:yet )?(?:submitted|given|provided|sent|"
                        rf"handed in)|missing|without (?:a |their |the )?{DOC_NOUNS}|still owe|pending)\b[\s\S]*?"
                        rf"\b{DOC_NOUNS}\b|\bmissing {DOC_NOUNS}\b|\b{DOC_NOUNS} (?:check|missing)\b", re.I)
VAULT_RE = re.compile(r"\b(everything (?:we have|on file)|all (?:the )?(?:documents|files|records|papers) "
                      r"(?:for|of|on|about)|document vault|documents? (?:for|of|on)\s+[A-Z]|[A-Z][a-z]+'s "
                      r"(?:documents|file|papers|records)|show (?:me )?the file (?:for|of|on))\b")
POLICY = r"(polic(?:y|ies)|code of conduct|handbook|guidelines|sop)"
SEND_RE = re.compile(rf"\b(send|share|circulate|email|distribute|roll out)\b[\s\S]{{0,80}}\b{POLICY}\b[\s\S]{{0,80}}"
                     rf"\b(everyone|all|staff|employees|team|company|track|acknowledg)", re.I)
STATUS_RE = re.compile(rf"\b(who|which|how many|show|status|track)\b[\s\S]{{0,60}}\b(read|acknowledg\w*|signed|"
                       rf"confirmed)\b[\s\S]{{0,60}}\b{POLICY}\b|\b{POLICY}\b[\s\S]{{0,40}}\backnowledg\w*\b", re.I)
REMIND_RE = re.compile(rf"\bremind\w*\b[\s\S]{{0,80}}\b({POLICY}|acknowledg\w*|the rest|haven'?t|have not|"
                       rf"not (?:yet )?(?:read|acknowledged))\b", re.I)
TYPE_OVERRIDE = re.compile(r"\bas (?:an? |the )?(invoice|receipt|cv|resume|contract|offer letter|policy|cnic|"
                           r"degree|experience letter|photo|bank details)\b", re.I)
OVERRIDE_MAP = {"resume": "cv", "offer letter": "offer_letter", "experience letter": "experience",
                "bank details": "bank"}


def intent_of(text: str, has_files: bool) -> str | None:
    if REMIND_RE.search(text):
        return "policy_remind"
    if SEND_RE.search(text):
        return "policy_send"
    if STATUS_RE.search(text):
        return "policy_status"
    if has_files and (FILE_RE.search(text) or TYPE_OVERRIDE.search(text) or not text.strip()
                      or re.fullmatch(r"\s*(file|upload|uploaded|here|this|these)\W*", text, re.I)):
        return "file"
    if MISSING_RE.search(text):
        return "missing"
    if VAULT_RE.search(text):
        return "vault"
    return None


def owns(text: str) -> bool:
    """Requests the Documents agent owns outright (the orchestrator sends the whole message here)."""
    return bool(FILE_RE.search(text) or MISSING_RE.search(text) or SEND_RE.search(text) or STATUS_RE.search(text)
                or REMIND_RE.search(text) or re.search(r"\bdocument vault\b|\beverything we have (?:for|on)\b",
                                                       text, re.I))


def _db(ctx: Ctx):
    db = getattr(ctx, "db", None)
    if db is None:
        raise AgentError("Document records are not available here.")
    return db


def _hr_only(ctx: Ctx, what: str) -> None:
    if not ctx.user.has("hr", "documents"):
        raise AgentError(f"Only HR or the Documents team can {what}.")


def _table(title: str, rows: list[dict[str, Any]], columns: list[str], body: str = "", **kw) -> Card:
    return Card(kind="result", agent=AGENT, title=title, body=body, data={"columns": columns, "rows": rows}, **kw)


def handle(ctx: Ctx, intent: str, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    return {"file": auto_file, "missing": missing, "vault": vault, "policy_send": policy_send,
            "policy_status": policy_status, "policy_remind": policy_remind}[intent](ctx, text, slots)


# ---------------------------------------------------------------------------- auto-filing

def auto_file(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    from ...db.hr_models import Employee
    from ...db.models import Candidate

    files = [f for f in (getattr(ctx, "attachments", None) or []) if f.get("kind") != "output"]
    if not files:
        return {"question": "Attach the files to file: click the paperclip next to the message box, choose them, "
                            "and send 'File these in Drive'."}
    db = getattr(ctx, "db", None)
    people: dict[str, int | None] = {}
    if db is not None:
        people.update({e.full_name: e.id for e in db.scalars(select(Employee))})
        for c in db.scalars(select(Candidate.full_name)):
            people.setdefault(c, None)
    folders = (D.S.get_policy(db)["documents"]["folders"] if db is not None else {})
    forced = TYPE_OVERRIDE.search(text)
    forced_type = OVERRIDE_MAP.get(forced.group(1).lower(), forced.group(1).lower()) if forced else None
    rows, plan, warnings = [], [], []
    for f in files:
        g = C.classify(f["name"], f.get("text") or "", list(people))
        if forced_type and len(files) == 1:
            g = C.Guess(forced_type, 1.0, "you said so", g.person)
        folder = C.folder_for(g.type, g.person, folders)
        emp_id = people.get(g.person) if g.person else None
        rows.append({"file": f["name"], "recognised as": g.label, "confidence": f"{g.confidence:.0%}",
                     "why": g.reason, "folder": folder, "person": g.person or "-"})
        plan.append({"path": f["path"], "name": f["name"], "type": g.type, "folder": folder, "person": g.person,
                     "employee_id": emp_id, "confidence": g.confidence, "title": f"{g.label}: {f['name']}"})
        if g.confidence < 0.55:
            warnings.append(f"{f['name']}: not sure it is a {g.label.lower()} ({g.reason}). To correct it, send "
                            f"'File it as a contract' (or invoice, CV, policy ...) with the file attached.")
        if "{name}" in (folders.get(g.type) or "") and not g.person:
            warnings.append(f"{f['name']}: no employee's name found in it, so it goes to 'Unassigned'. Rename the "
                            "file with the person's name, or file it from their HR record.")
    card = _table("Where each file will go", rows, ["file", "recognised as", "confidence", "folder", "person", "why"],
                  "Nothing is filed until you approve. Files about an employee are also added to their document "
                  "vault.", warnings=warnings, untrusted=True)
    details = [Detail(p["name"], f"{p['folder']}") for p in plan]
    return {"cards": [card], "proposals": [Proposal(
        tool="documents_file", args={"files": plan, "_actor": ctx.user.id},
        summary=f"File {len(plan)} document(s) in Drive", details=details, warnings=warnings)]}


# ---------------------------------------------------------------------------- missing documents

def missing(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    _hr_only(ctx, "check employees' documents")
    db = _db(ctx)
    kind = D.doc_type_in(text)
    rows, wanted = D.missing(db, kind)
    what = wanted[0]["title"] if kind and wanted else "required documents"
    total = len(D.active_employees(db))
    if not rows:
        return {"cards": [Card(kind="text", agent=AGENT, title=f"Everyone has submitted their {what}",
                               body=f"All {total} current employee(s) have their {what} on file.")]}
    title = f"Employees without their {what}" if kind else "Missing documents"
    body = (f"{len(rows)} of {total} current employee(s) have not submitted their {what}. A document counts as "
            "submitted when it was filed in AgentsMind or HR ticked it on the employee's compliance checklist.")
    cols = ["employee", "department", "missing", "joined", "days_since_joining"]
    first = rows[0]["employee"].split(" ", 1)[1]
    return {"cards": [_table(title, rows, cols, body, options=[f"Show everything we have for {first}"])]}


# ---------------------------------------------------------------------------- vault

def _who(ctx: Ctx, text: str, slots: dict[str, Any]):
    db = _db(ctx)
    choice = slots.get("doc_person")
    matches = D.match_employees(db, f"{text} {choice or ''}")
    if len(matches) == 1:
        return matches[0], None
    if not matches:
        return None, {"question": "Whose documents? Give the employee's full name, for example 'Show everything we "
                                  "have for Sara Khan'."}
    return None, {"question": "Which employee do you mean?", "ask": "doc_person",
                  "options": [f"{e.full_name} ({e.code}, {e.department or 'no department'})" for e in matches[:6]],
                  "slots": {**slots, "doc_person": ""}}


def vault(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    _hr_only(ctx, "open an employee's document vault")
    e, ask = _who(ctx, text, slots)
    if ask:
        return ask
    db = _db(ctx)
    v = D.vault(db, e)
    items = v["items"]
    seen = {i["document"].lower() for i in items}
    r = ctx.read(AGENT, "drive_search", {"query": e.full_name, "page_size": 20})
    if r.ok:
        for f in (r.data or {}).get("items", []):
            if f["name"].lower() not in seen and not any(f["name"].lower() in i["source"].lower() for i in items):
                items.append({"document": f["name"], "status": "in Drive", "source": f.get("path") or "Drive",
                              "link": f.get("web_link") or ""})
    links = [{"label": i["document"][:60], "url": i["link"]} for i in items if i.get("link")][:12]
    on = sum(1 for i in items if i["status"] != "MISSING")
    body = f"{on} document(s) on record for {e.full_name} ({e.code}, {e.job_title or 'no job title'})."
    warnings = [f"Missing: {', '.join(v['missing'])}."] if v["missing"] else []
    opts = [f"Which employees haven't submitted their {v['missing'][0].split(' /')[0]}?"] if v["missing"] else []
    return {"cards": [_table(f"Document vault: {e.full_name}", [{k: i[k] for k in ("document", "status", "source")}
                                                                for i in items],
                             ["document", "status", "source"], body, warnings=warnings, links=links, options=opts)]}


# ---------------------------------------------------------------------------- policy acknowledgement

def _policy_query(text: str) -> str:
    m = re.search(r"\b(?:the\s+)?(?:new|updated|revised|latest|current)?\s*([a-z][a-z &-]{1,40}?)\s+"
                  r"(polic(?:y|ies)|handbook|guidelines|sop)\b", text, re.I)
    if m:
        topic = re.sub(r"^(?:the|our|new|updated|revised|latest|current)\s+", "", m.group(1).strip(), flags=re.I)
        return f"{topic} {m.group(2)}".strip()
    if re.search(r"code of conduct", text, re.I):
        return "code of conduct"
    return "policy"


def _find_policy(ctx: Ctx, query: str) -> dict[str, Any]:
    words = [w for w in re.findall(r"[a-z]+", query.lower()) if w not in ("policy", "policies", "the")]
    tries = [query] + ([words[0]] if words else []) + ["policy"]
    for q in tries:
        r = ctx.read(AGENT, "drive_search", {"query": q, "page_size": 10})
        if not r.ok:
            raise AgentError(r.error or "Drive could not be searched.")
        items = (r.data or {}).get("items", [])
        if items:
            def score(f):
                n = re.sub(r"[_\-.]+", " ", f["name"].lower())
                return (sum(1 for w in words if w in n), "polic" in n or "conduct" in n, -len(n))
            best = max(items, key=score)
            if not words or score(best)[0]:
                return best
    raise AgentError(f"No policy file matching '{query}' was found in Drive.")


def _title(name: str) -> str:
    stem = re.sub(r"\.(md|txt|pdf|docx?)$", "", name, flags=re.I)
    return re.sub(r"[_\-]+", " ", stem).strip().title()


def policy_send(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    _hr_only(ctx, "send policies for acknowledgement")
    db = _db(ctx)
    f = _find_policy(ctx, _policy_query(text))
    staff = [e for e in D.active_employees(db) if e.email]
    no_email = [e.full_name for e in D.active_employees(db) if not e.email]
    if not staff:
        raise AgentError("There are no current employees with an email address in HR > Employees.")
    days = int(D.S.get_policy(db)["documents"].get("policy_ack_days") or 7)
    m = re.search(r"\bwithin (\d{1,2}) days?\b|\bby (\d{1,2}) days?\b", text)
    if m:
        days = int(m.group(1) or m.group(2))
    title = _title(f["name"])
    recipients = [{"employee_id": e.id, "name": e.full_name, "email": e.email} for e in staff]
    due = date.today() + timedelta(days=days)
    warnings = [f"No email address for: {', '.join(no_email)}; they will not receive it."] if no_email else []
    rows = [{"employee": f"{e.code} {e.full_name}", "email": e.email, "department": e.department} for e in staff]
    card = _table(f"Send for acknowledgement: {title}", rows, ["employee", "email", "department"],
                  f"Each person gets the policy as a PDF and a personal link to confirm they have read it, by "
                  f"{due.strftime('%d %B %Y')}. Ask 'Who has read the {title}?' at any time, and 'Remind the rest' to "
                  "chase those who have not.", warnings=warnings)
    return {"cards": [card], "proposals": [Proposal(
        tool="documents_policy_send",
        args={"file_id": f["id"], "title": title, "recipients": recipients, "due_days": days, "_actor": ctx.user.id},
        summary=f"Email the {title} to {len(recipients)} employee(s) and track who acknowledges it",
        details=[Detail("Policy file", f.get("path") or f["name"]), Detail("Recipients", str(len(recipients))),
                 Detail("Acknowledge by", due.strftime("%d %B %Y"))], warnings=warnings)]}


def _campaign(ctx: Ctx, text: str):
    c = D.find_campaign(_db(ctx), text)
    if c is None:
        raise AgentError("No policy has been sent for acknowledgement yet. Try: 'Send the leave policy to everyone "
                         "and track who has read it'.")
    return c


def policy_status(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    _hr_only(ctx, "see policy acknowledgements")
    c = _campaign(ctx, text)
    rows = D.campaign_rows(_db(ctx), c)
    done = sum(1 for r in rows if r["status"] == "acknowledged")
    waiting = len(rows) - done
    overdue = c.due_date and c.due_date < date.today() and waiting
    body = f"{done} of {len(rows)} acknowledged" + (f"; {waiting} still to confirm" if waiting else "; everyone has "
                                                    "confirmed") + (f" (due {c.due_date.strftime('%d %B %Y')})."
                                                                    if c.due_date else ".")
    warnings = [f"{waiting} acknowledgement(s) are overdue."] if overdue else []
    rows.sort(key=lambda r: (r["status"] == "acknowledged", r["name"]))
    return {"cards": [_table(f"Acknowledgements: {c.title}", rows, ["name", "email", "status", "acknowledged",
                                                                     "reminders"], body, warnings=warnings,
                             options=[f"Remind the {waiting} who have not acknowledged the {c.title}"]
                             if waiting else [])]}


def policy_remind(ctx: Ctx, text: str, slots: dict[str, Any]) -> dict[str, Any]:
    _hr_only(ctx, "send policy reminders")
    c = _campaign(ctx, text)
    rows = [r for r in D.campaign_rows(_db(ctx), c) if r["status"] != "acknowledged"]
    if not rows:
        return {"cards": [Card(kind="text", agent=AGENT, title=f"Everyone has acknowledged the {c.title}",
                               body="There is nobody to remind.")]}
    return {"cards": [_table(f"Reminders: {c.title}", rows, ["name", "email", "reminders", "sent"],
                             f"{len(rows)} person(s) have not acknowledged yet. Each gets a reminder with a new link.")],
            "proposals": [Proposal(tool="documents_policy_remind", args={"campaign_id": c.id, "_actor": ctx.user.id},
                                   summary=f"Remind {len(rows)} person(s) to acknowledge the {c.title}",
                                   details=[Detail("To", ", ".join(r["name"] for r in rows[:10]) +
                                                   (" ..." if len(rows) > 10 else ""))])]}
