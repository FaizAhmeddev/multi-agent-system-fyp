"""Document endpoints: the public policy acknowledgement page (opened from the email, no sign-in) and
downloads of filed documents (signed-in HR, IT and Finance staff)."""
from __future__ import annotations

from html import escape
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import audit
from ..auth.deps import client_ip, require_roles
from ..db.hr_models import Employee
from ..db.models import User
from ..db.ops_models import EmployeeDocument, PolicyAck, PolicyCampaign
from ..db.session import get_db
from . import classify
from . import service as D

router = APIRouter(prefix="/api", tags=["documents"])


def filed_root() -> Path:
    """Where the sandbox Drive keeps filed documents (the same folder workspace-mcp writes to)."""
    import os

    from ..settings import REPO_ROOT

    return (Path(os.environ.get("WORKSPACE_DATA_DIR") or REPO_ROOT / "data") / "drive_filed").resolve()
TOKEN_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(title)}</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#f6f7f9;color:#1f2933;margin:0}}
main{{max-width:34rem;margin:3rem auto;background:#fff;border:1px solid #e3e6ea;border-radius:12px;padding:2rem}}
h1{{font-size:1.35rem;margin:0 0 1rem}} p{{line-height:1.55}} .muted{{color:#5b6670;font-size:.9rem}}
button{{background:#1d4ed8;color:#fff;border:0;border-radius:8px;padding:.75rem 1.25rem;font-size:1rem;cursor:pointer}}
button:focus-visible{{outline:3px solid #93c5fd;outline-offset:2px}} a{{color:#1d4ed8}}
.ok{{color:#166534;font-weight:600}}
</style></head><body><main>{body}</main></body></html>"""
    return HTMLResponse(html, status_code=status, headers={"Cache-Control": "no-store"})


def _check(token: str) -> None:
    if not (20 <= len(token) <= 64) or not set(token) <= TOKEN_CHARS:
        raise HTTPException(404, "Not found")


@router.get("/public/policy-ack/{token}", response_class=HTMLResponse, include_in_schema=False)
def ack_page(token: str, db: Session = Depends(get_db)) -> HTMLResponse:
    _check(token)
    a, c = D.lookup(db, token)
    if a is None or c is None:
        return _page("Link not valid", "<h1>This link is not valid</h1><p>It may have been replaced by a newer "
                                       "reminder email. Use the link in the latest email, or reply to HR.</p>", 404)
    pdf = f'<p><a href="/api/public/policy-ack/{escape(token)}/policy.pdf">Read the policy (PDF)</a></p>' \
        if c.pdf_path else ""
    if a.acknowledged_at:
        return _page("Already acknowledged", f"<h1>{escape(c.title)}</h1><p class='ok'>You acknowledged this policy "
                                             f"on {a.acknowledged_at.strftime('%d %B %Y')}. Thank you.</p>{pdf}")
    due = f"<p class='muted'>Please confirm by {c.due_date.strftime('%d %B %Y')}.</p>" if c.due_date else ""
    return _page("Acknowledge policy", f"""<h1>{escape(c.title)}</h1>
<p>Dear {escape(a.name)}, please read the policy, then confirm below.</p>{pdf}{due}
<form method="post" action="/api/public/policy-ack/{escape(token)}">
<p><label><input type="checkbox" name="confirm" value="yes" required> I have read and understood the
{escape(c.title)} and agree to follow it.</label></p>
<button type="submit">I acknowledge</button></form>""")


@router.post("/public/policy-ack/{token}", response_class=HTMLResponse, include_in_schema=False)
async def ack_submit(token: str, request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    _check(token)
    form = (await request.body()).decode("utf-8", "ignore")
    if "confirm=yes" not in form:
        return _page("Please confirm", "<h1>Please tick the box</h1><p>Go back and tick the box to confirm.</p>", 400)
    a, c, already = D.acknowledge(db, token, client_ip(request))
    if a is None or c is None:
        return _page("Link not valid", "<h1>This link is not valid</h1><p>Use the link in the latest email.</p>", 404)
    if not already:
        audit(db, "policy.acknowledged", actor_email=a.email, target_type="policy_campaign", target_id=str(c.id),
              ip=client_ip(request))
    return _page("Thank you", f"<h1>{escape(c.title)}</h1><p class='ok'>Thank you, {escape(a.name.split()[0])}. "
                              "Your acknowledgement has been recorded.</p><p class='muted'>You can close this "
                              "page.</p>")


@router.get("/public/policy-ack/{token}/policy.pdf", include_in_schema=False)
def ack_pdf(token: str, db: Session = Depends(get_db)) -> FileResponse:
    _check(token)
    a, c = D.lookup(db, token)
    if a is None or c is None or not c.pdf_path or not Path(c.pdf_path).is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(c.pdf_path, media_type="application/pdf", filename=f"{c.title}.pdf")


@router.get("/documents/records/{doc_id}/file")
def filed_document(doc_id: int, user: User = Depends(require_roles("hr", "documents")),
                   db: Session = Depends(get_db)) -> FileResponse:
    d = db.get(EmployeeDocument, doc_id)
    if d is None:
        raise HTTPException(404, "Not found")
    if d.employee_id and not ({"admin", "hr"} & set(user.role_names)):
        raise HTTPException(403, "Only HR can open documents on an employee's file.")
    root = filed_root()
    p = (root / d.drive_path).resolve()
    if not d.drive_path or not p.is_relative_to(root) or not p.is_file():
        if d.web_link:
            raise HTTPException(409, f"This document is in Google Drive: {d.web_link}")
        raise HTTPException(404, "The file is no longer in the sandbox Drive.")
    return FileResponse(p, filename=p.name)


HR = require_roles("hr", "documents")  # employee documents: HR and the Documents team


@router.get("/documents/records")
def filed_documents(user: User = Depends(require_roles("hr", "documents")), db: Session = Depends(get_db)) -> dict:
    """Documents filed by AgentsMind (auto-filing). Documents on an employee's file are shown to HR only."""
    hr = bool({"admin", "hr"} & set(user.role_names))
    stmt = select(EmployeeDocument, Employee).outerjoin(Employee).order_by(EmployeeDocument.id.desc()).limit(500)
    items = []
    for d, e in db.execute(stmt):
        if d.employee_id and not hr:
            continue
        items.append({"id": d.id, "name": d.original_name or d.title, "type": classify.TYPES.get(d.doc_type, d.doc_type),
                      "folder": d.folder, "employee": f"{e.code} {e.full_name}" if e else (d.person_name or ""),
                      "filed": d.created_at.isoformat(), "web_link": d.web_link,
                      "download": f"/api/documents/records/{d.id}/file"})
    return {"items": items}


@router.get("/documents/missing")
def missing_documents(doc_type: str | None = None, _: User = Depends(HR), db: Session = Depends(get_db)) -> dict:
    rows, wanted = D.missing(db, doc_type or None)
    return {"items": rows, "checked": wanted, "required": D.required(db), "employees": len(D.active_employees(db))}


@router.get("/documents/policy-campaigns")
def campaigns(_: User = Depends(HR), db: Session = Depends(get_db)) -> dict:
    out = []
    for c in db.scalars(select(PolicyCampaign).order_by(PolicyCampaign.id.desc())):
        total = db.scalar(select(func.count(PolicyAck.id)).where(PolicyAck.campaign_id == c.id)) or 0
        done = db.scalar(select(func.count(PolicyAck.id)).where(PolicyAck.campaign_id == c.id,
                                                               PolicyAck.acknowledged_at.is_not(None))) or 0
        out.append({"id": c.id, "title": c.title, "sent": c.created_at.isoformat(),
                    "due_date": c.due_date.isoformat() if c.due_date else None, "total": total, "acknowledged": done,
                    "rows": D.campaign_rows(db, c)})
    return {"items": out}


@router.post("/documents/policy-campaigns/{cid}/remind")
def remind(cid: int, request: Request, user: User = Depends(HR), db: Session = Depends(get_db),
           idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    import uuid

    if db.get(PolicyCampaign, cid) is None:
        raise HTTPException(404, detail={"code": "not_found", "message": "Policy campaign not found."})
    out = D.run_policy_remind(db, {"campaign_id": cid, "_actor": user.id},
                              f"ui-{user.id}-{idempotency_key or uuid.uuid4().hex}")
    audit(db, "policy.reminders_sent", actor_user_id=user.id, actor_email=user.email, target_type="policy_campaign",
          target_id=str(cid), ip=client_ip(request), detail={"reminded": out["reminded"]})
    return out
