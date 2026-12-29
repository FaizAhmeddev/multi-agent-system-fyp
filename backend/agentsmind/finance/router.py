"""Finance endpoints: tax invoice and salary certificate PDFs, and lists for the Finance team."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import audit
from ..auth.deps import client_ip, require_roles
from ..db.models import User
from ..db.ops_models import PurchaseRequest, SalaryAdvance, TaxCertificate, TaxInvoice
from ..db.session import get_db
from . import service as F

router = APIRouter(prefix="/api/finance", tags=["finance"])
FINANCE = require_roles("finance")


def _file(path: str | None, name: str) -> FileResponse:
    p = Path(path or "")
    if not path or not p.is_file() or not p.resolve().is_relative_to(F.DOCS.resolve()):
        raise HTTPException(404, "The PDF is not available.")
    return FileResponse(p, media_type="application/pdf", filename=name)


@router.get("/invoices/{inv_id}/pdf")
def invoice_pdf(inv_id: int, _: User = Depends(FINANCE), db: Session = Depends(get_db)) -> FileResponse:
    inv = db.get(TaxInvoice, inv_id)
    return _file(inv.pdf_path if inv else None, f"{inv.number if inv else 'invoice'}.pdf")


@router.get("/certificates/{cid}/pdf")
def certificate_pdf(cid: int, user: User = Depends(require_roles("finance", "hr")),
                    db: Session = Depends(get_db)) -> FileResponse:
    c = db.get(TaxCertificate, cid)
    return _file(c.pdf_path if c else None, Path(c.pdf_path).name if c and c.pdf_path else "certificate.pdf")


STAFF = require_roles("finance", "hr", "it", "employee")
NEXT = {"finance": "Finance to approve", "admin": "Administrator to approve", "order": "Order to be recorded",
        "none": ""}


@router.get("/purchase-requests")
def purchase_requests(user: User = Depends(STAFF), db: Session = Depends(get_db)) -> dict:
    stmt = select(PurchaseRequest).order_by(PurchaseRequest.id.desc()).limit(200)
    if not ({"finance", "admin"} & set(user.role_names)):  # staff see their own requests
        stmt = stmt.where(PurchaseRequest.requested_by_user_id == user.id)
    items = []
    for p in db.scalars(stmt):
        why = F.can_decide(p, user.id, user.role_names)
        items.append({**F.pr_dict(p), "next": NEXT[F.next_step(p)], "can_decide": not why, "why_not": why,
                      "can_order": p.status == "approved" and bool({"finance", "admin"} & set(user.role_names))})
    return {"items": items}


@router.get("/budgets")
def budgets(_: User = Depends(STAFF), db: Session = Depends(get_db)) -> dict:
    depts = list((F.fin(db).get("budgets") or {}).keys())
    rows = [{"department": d, **F.budget_check(db, d, 0)} for d in depts]
    ty = F.tax_year(date.today())
    return {"fiscal_year": f"July {ty - 1} to June {ty}", "items": rows,
            "admin_approval_above": float(F.fin(db).get("admin_approval_above") or 0)}


class DecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(approve|reject)$")
    note: str = Field(default="", max_length=500)


class OrderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vendor: str = Field(default="", max_length=200)
    order_ref: str = Field(default="", max_length=100)


def _act(fn, db: Session, user: User, args: dict, key: str | None, request: Request, action: str, target: str) -> dict:
    """A decision taken on the Finance page: the click is the person's approval; the same rules as the assistant
    apply (never your own request, Finance first, an administrator for large or over-budget requests)."""
    import uuid

    try:
        out = fn(db, {**args, "_actor": user.id}, f"ui-{user.id}-{key or uuid.uuid4().hex}")
    except PermissionError as exc:
        raise HTTPException(403, detail={"code": "not_allowed", "message": str(exc)}) from exc
    except RuntimeError as exc:
        raise HTTPException(404, detail={"code": "not_found", "message": str(exc)}) from exc
    audit(db, action, actor_user_id=user.id, actor_email=user.email, target_type="purchase_request", target_id=target,
          ip=client_ip(request), detail={k: v for k, v in args.items() if k != "_actor"})
    return out


@router.post("/purchase-requests/{number}/decide")
def decide(number: str, body: DecideIn, request: Request, user: User = Depends(STAFF), db: Session = Depends(get_db),
           idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    return _act(F.run_purchase_decide, db, user, {"number": number, **body.model_dump()}, idempotency_key, request,
                f"purchase.{body.decision}", number)


@router.post("/purchase-requests/{number}/order")
def order(number: str, body: OrderIn, request: Request, user: User = Depends(FINANCE), db: Session = Depends(get_db),
          idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    return _act(F.run_purchase_order, db, user, {"number": number, **body.model_dump()}, idempotency_key, request,
                "purchase.ordered", number)


@router.get("/invoices")
def invoices(_: User = Depends(FINANCE), db: Session = Depends(get_db)) -> dict:
    return {"items": [F.invoice_dict(i) for i in db.scalars(select(TaxInvoice).order_by(TaxInvoice.id.desc()))]}


@router.get("/certificates")
def certificates(_: User = Depends(require_roles("finance", "hr")), db: Session = Depends(get_db)) -> dict:
    from ..db.hr_models import Employee

    out = []
    for c, e in db.execute(select(TaxCertificate, Employee).join(Employee).order_by(TaxCertificate.tax_year.desc(),
                                                                                    TaxCertificate.number)):
        out.append({"id": c.id, "number": c.number, "tax_year": c.tax_year, "employee": f"{e.code} {e.full_name}",
                    "salary": c.salary, "tax": c.tax, "basis": c.basis,
                    "emailed": c.emailed_at.isoformat() if c.emailed_at else None,
                    "pdf": f"/api/finance/certificates/{c.id}/pdf"})
    return {"items": out}


@router.get("/advances")
def advances(_: User = Depends(require_roles("finance", "hr")), db: Session = Depends(get_db)) -> dict:
    return {"items": [F.advance_dict(db, a) for a in db.scalars(select(SalaryAdvance).order_by(SalaryAdvance.id.desc()))]}
