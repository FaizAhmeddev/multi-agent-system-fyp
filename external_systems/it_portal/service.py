"""IT Helpdesk business logic, shared by the REST API, the public form and the staff screens."""
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from portal_common.core import EXT_FOR, new_token, safe_filename, sha256_hex, sniff_type, utcnow

from .models import (
    ACCOUNT_STATUSES,
    ASSET_STATUSES,
    CATEGORIES,
    DEPARTMENTS,
    DEV_ACCESS,
    DEV_SOFTWARE,
    PRIORITIES,
    STANDARD_ACCESS,
    STANDARD_SOFTWARE,
    STATUSES,
    TRANSITIONS,
    Asset,
    Attachment,
    AuditEvent,
    Comment,
    CompanyAccount,
    Ticket,
    parse_ticket_number,
    response_time_text,
    sla_due,
    ticket_number,
)

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_UPLOAD_TYPES = ("application/pdf", "image/png", "image/jpeg", "text/plain")

Category = Literal["network", "hardware", "software", "account", "email", "printer", "other"]
Priority = Literal["low", "medium", "high", "urgent"]
Status = Literal["open", "in_progress", "resolved", "closed"]
assert set(Category.__args__) == set(CATEGORIES) and set(Priority.__args__) == set(PRIORITIES)


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class TicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requester_name: str = Field(min_length=2, max_length=200)
    requester_email: EmailStr
    department: str = Field(min_length=2, max_length=80)
    category: Category
    priority: Priority = "medium"
    summary: str = Field(default="", max_length=200)
    description: str = Field(min_length=10, max_length=5000)

    @field_validator("requester_name", "summary", "description")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("department")
    @classmethod
    def _dept(cls, v: str) -> str:
        v = " ".join(v.split())
        for d in DEPARTMENTS:
            if d.lower() == v.lower():
                return d
        raise ValueError(f"must be one of: {', '.join(DEPARTMENTS)}")


class StatusChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status
    comment: str = Field(default="", max_length=5000)


class CommentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(min_length=1, max_length=5000)
    internal: bool = False


def _audit(db: Session, actor: str, action: str, target: str, detail: dict[str, Any] | None = None) -> None:
    db.add(AuditEvent(actor=actor, action=action, target=target, detail=detail or {}))


def ticket_out(t: Ticket, *, include_internal: bool = True) -> dict[str, Any]:
    return {
        "number": t.number, "id": t.id, "requester_name": t.requester_name, "requester_email": t.requester_email,
        "department": t.department, "category": t.category, "category_label": CATEGORIES[t.category],
        "priority": t.priority, "summary": t.summary, "description": t.description, "status": t.status,
        "status_label": STATUSES[t.status], "assignee": t.assignee, "source": t.source,
        "sla_due_at": t.sla_due_at.isoformat(), "sla_breached": bool(t.status in ("open", "in_progress")
                                                                       and t.sla_due_at < utcnow()),
        "expected_response": response_time_text(t.priority),
        "created_at": t.created_at.isoformat(), "updated_at": t.updated_at.isoformat(),
        "resolved_at": t.resolved_at.isoformat() if t.resolved_at else None,
        "closed_at": t.closed_at.isoformat() if t.closed_at else None,
        "comments": [{"author": c.author, "body": c.body, "internal": c.internal, "created_at": c.created_at.isoformat()}
                     for c in t.comments if include_internal or not c.internal],
        "attachments": [{"name": a.original_name, "mime_type": a.mime_type, "size_bytes": a.size_bytes}
                        for a in t.attachments],
    }


def get_ticket(db: Session, number: str) -> Ticket:
    tid = parse_ticket_number(number)
    t = db.get(Ticket, tid) if tid else None
    if t is None:
        raise ServiceError(404, "not_found", f"No ticket {number}.")
    return t


def check_tracking(t: Ticket, token: str | None) -> bool:
    return bool(token) and sha256_hex(token) == t.tracking_hash


def validate_upload(filename: str, data: bytes) -> tuple[str, str]:
    """Return (safe_name, mime). Raises ServiceError on a bad file."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise ServiceError(413, "file_too_large", "The attachment is larger than 5 MB.")
    if not data:
        raise ServiceError(422, "empty_file", "The attachment is empty.")
    mime = sniff_type(data)
    if mime not in ALLOWED_UPLOAD_TYPES:
        raise ServiceError(415, "file_type", "Attach a PDF, PNG, JPEG or plain text file.")
    return safe_filename(filename), mime


def create_ticket(db: Session, data: TicketIn, *, actor: str, source: str = "portal",
                  idempotency_key: str | None = None, attachment: tuple[str, bytes] | None = None,
                  upload_dir: Path | None = None) -> tuple[Ticket, str | None, bool]:
    """Returns (ticket, tracking_token or None on replay, created)."""
    if idempotency_key:
        existing = db.scalar(select(Ticket).where(Ticket.idempotency_key == idempotency_key))
        if existing is not None:
            return existing, None, False
    att = None
    if attachment is not None:
        safe, mime = validate_upload(*attachment)
        att = (safe, mime, attachment[1])
    token = new_token(18)
    now = utcnow()
    summary = data.summary or (data.description.splitlines()[0][:120] if data.description else "")
    t = Ticket(requester_name=data.requester_name, requester_email=str(data.requester_email).lower(),
               department=data.department, category=data.category, priority=data.priority, summary=summary,
               description=data.description, status="open", source=source, tracking_hash=sha256_hex(token),
               idempotency_key=idempotency_key, sla_due_at=sla_due(data.priority, now), created_at=now, updated_at=now)
    db.add(t)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(Ticket).where(Ticket.idempotency_key == idempotency_key))
        if existing is not None:
            return existing, None, False
        raise
    if att is not None and upload_dir is not None:
        safe, mime, raw = att
        upload_dir.mkdir(parents=True, exist_ok=True)
        stored = uuid.uuid4().hex + EXT_FOR[mime]
        (upload_dir / stored).write_bytes(raw)  # random name: the original name never touches the filesystem
        db.add(Attachment(ticket_id=t.id, original_name=safe, stored_name=stored, mime_type=mime,
                          size_bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()))
    _audit(db, actor, "ticket.create", ticket_number(t.id), {"source": source, "priority": data.priority})
    db.commit()
    return t, token, True


def query_tickets(db: Session, *, status: str = "", priority: str = "", category: str = "", q: str = "",
                  assignee: str = "", requester_email: str = "", sort: str = "created_at", order: str = "desc",
                  page: int = 1, page_size: int = 25) -> tuple[list[Ticket], int]:
    stmt = select(Ticket)
    if status:
        stmt = stmt.where(Ticket.status == status)
    if priority:
        stmt = stmt.where(Ticket.priority == priority)
    if category:
        stmt = stmt.where(Ticket.category == category)
    if assignee:
        stmt = stmt.where(Ticket.assignee == assignee)
    if requester_email:
        stmt = stmt.where(Ticket.requester_email == requester_email.lower())
    if q:
        like = f"%{q.strip().lower()}%"
        tid = parse_ticket_number(q)
        conds = [func.lower(Ticket.summary).like(like), func.lower(Ticket.description).like(like),
                 func.lower(Ticket.requester_name).like(like)]
        if tid:
            conds.append(Ticket.id == tid)
        stmt = stmt.where(or_(*conds))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    col = {"created_at": Ticket.created_at, "sla_due_at": Ticket.sla_due_at, "priority": Ticket.priority,
           "status": Ticket.status, "id": Ticket.id}.get(sort, Ticket.created_at)
    stmt = stmt.order_by(col.desc() if order == "desc" else col.asc(), Ticket.id.desc())
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    return list(db.scalars(stmt)), total


def change_status(db: Session, number: str, change: StatusChangeIn, *, actor: str) -> Ticket:
    t = get_ticket(db, number)
    if change.status == t.status:
        raise ServiceError(409, "no_change", f"{t.number} is already {STATUSES[t.status].lower()}.")
    if change.status not in TRANSITIONS[t.status]:
        allowed = ", ".join(STATUSES[s] for s in sorted(TRANSITIONS[t.status])) or "none (ticket is closed)"
        raise ServiceError(409, "invalid_transition",
                           f"{t.number} cannot go from {STATUSES[t.status]} to {STATUSES[change.status]}. "
                           f"Allowed: {allowed}.")
    old = t.status
    t.status = change.status
    now = utcnow()
    if change.status == "resolved":
        t.resolved_at = now
    if change.status == "closed":
        t.closed_at = now
    if change.status in ("open", "in_progress"):
        t.resolved_at = None
    if change.comment.strip():
        db.add(Comment(ticket_id=t.id, author=actor, body=change.comment.strip(), internal=False))
    _audit(db, actor, "ticket.status", t.number, {"from": old, "to": change.status})
    db.commit()
    db.refresh(t)
    return t


def add_comment(db: Session, number: str, data: CommentIn, *, actor: str) -> Ticket:
    t = get_ticket(db, number)
    if t.status == "closed":
        raise ServiceError(409, "ticket_closed", f"{t.number} is closed. Raise a new complaint instead.")
    db.add(Comment(ticket_id=t.id, author=actor, body=data.body.strip(), internal=data.internal))
    _audit(db, actor, "ticket.comment", t.number, {"internal": data.internal})
    db.commit()
    db.refresh(t)
    return t


def assign(db: Session, number: str, assignee: str, *, actor: str) -> Ticket:
    t = get_ticket(db, number)
    t.assignee = assignee.strip().lower()[:254]
    _audit(db, actor, "ticket.assign", t.number, {"assignee": t.assignee})
    db.commit()
    return t


# ── Inventory and company accounts ──────────────────────────────────────────

# SYNTHETIC stock so a new installation has laptops to issue. Serial numbers are invented.
SEED_LAPTOPS = [
    ("Dell Latitude 5450", "Core i7, 16 GB RAM, 512 GB SSD, 14 inch", 16),
    ("Dell Latitude 5450", "Core i7, 16 GB RAM, 512 GB SSD, 14 inch", 16),
    ("Lenovo ThinkPad T14 Gen 5", "Core i7, 32 GB RAM, 1 TB SSD, 14 inch", 32),
    ("Lenovo ThinkPad T14 Gen 5", "Core i7, 32 GB RAM, 1 TB SSD, 14 inch", 32),
    ("HP EliteBook 840 G11", "Core i5, 16 GB RAM, 512 GB SSD, 14 inch", 16),
    ("HP ProBook 450 G10", "Core i5, 8 GB RAM, 256 GB SSD, 15.6 inch", 8),
    ("HP ProBook 450 G10", "Core i5, 8 GB RAM, 256 GB SSD, 15.6 inch", 8),
    ("Apple MacBook Pro 14 (M3)", "Apple M3, 16 GB RAM, 512 GB SSD", 16),
]


def seed_inventory(db: Session) -> int:
    """Add the synthetic laptop stock once, when the inventory is empty."""
    if db.scalar(select(func.count(Asset.id))):
        return 0
    for i, (model, specs, ram) in enumerate(SEED_LAPTOPS, start=1):
        db.add(Asset(tag=f"LT-{i:04d}", kind="laptop", model=model, specs=specs, ram_gb=ram,
                     serial=f"SYN-{model.split()[0][:3].upper()}-{1000 + i}"))
    db.commit()
    return len(SEED_LAPTOPS)


class AssignLaptopIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee_name: str = Field(min_length=2, max_length=200)
    employee_email: EmailStr
    department: str = Field(default="", max_length=80)
    profile: Literal["developer", "standard"] = "standard"
    software: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=30)
    access: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=30)


class AccountIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str = Field(min_length=2, max_length=200)
    personal_email: EmailStr | None = None
    department: str = Field(default="", max_length=80)
    job_title: str = Field(default="", max_length=200)
    domain: str = Field(min_length=3, max_length=120, pattern=r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9-]+)+$")
    profile: Literal["developer", "standard"] = "standard"
    access: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=30)


def asset_out(a: Asset) -> dict[str, Any]:
    return {"tag": a.tag, "kind": a.kind, "model": a.model, "specs": a.specs, "serial": a.serial, "ram_gb": a.ram_gb,
            "status": a.status, "status_label": ASSET_STATUSES.get(a.status, a.status),
            "assigned_to_name": a.assigned_to_name, "assigned_to_email": a.assigned_to_email,
            "assigned_at": a.assigned_at.isoformat() if a.assigned_at else None, "software": list(a.software or []),
            "access": list(a.access or [])}


def account_out(c: CompanyAccount) -> dict[str, Any]:
    note = ("Recorded in the IT directory. The mailbox itself must be created in Google Workspace by IT "
            "(AgentsMind has no admin access).") if c.status == "mailbox_pending" else ""
    return {"email": c.email, "full_name": c.full_name, "personal_email": c.personal_email,
            "department": c.department, "job_title": c.job_title, "status": c.status,
            "status_label": ACCOUNT_STATUSES.get(c.status, c.status), "access": list(c.access or []),
            "created_at": c.created_at.isoformat(), "note": note}


def list_assets(db: Session, *, status: str = "", kind: str = "", assigned_to_email: str = "") -> list[Asset]:
    q = select(Asset).order_by(Asset.tag)
    if status:
        q = q.where(Asset.status == status)
    if kind:
        q = q.where(Asset.kind == kind)
    if assigned_to_email:
        q = q.where(func.lower(Asset.assigned_to_email) == assigned_to_email.lower())
    return list(db.scalars(q))


def assign_laptop(db: Session, data: AssignLaptopIn, *, actor: str, idempotency_key: str | None = None
                  ) -> tuple[Asset, bool]:
    """Issue a laptop from stock. Developers get the machine with the most memory; the same request (or the same
    person) never gets a second laptop."""
    if idempotency_key:
        prior = db.scalar(select(Asset).where(Asset.idempotency_key == idempotency_key))
        if prior is not None:
            return prior, False
    email = str(data.employee_email).lower()
    held = db.scalar(select(Asset).where(Asset.status == "assigned", func.lower(Asset.assigned_to_email) == email,
                                         Asset.kind == "laptop"))
    if held is not None:
        return held, False
    stock = list(db.scalars(select(Asset).where(Asset.status == "in_stock", Asset.kind == "laptop")))
    if not stock:
        raise ServiceError(409, "out_of_stock", "No laptop is in stock. Add laptops to the inventory or order more.")
    if data.profile == "developer":
        fit = [a for a in stock if a.ram_gb >= 16] or stock
        a = sorted(fit, key=lambda x: (-x.ram_gb, x.tag))[0]
    else:
        a = sorted(stock, key=lambda x: (x.ram_gb, x.tag))[0]
    base_sw = DEV_SOFTWARE if data.profile == "developer" else STANDARD_SOFTWARE
    base_ac = DEV_ACCESS if data.profile == "developer" else STANDARD_ACCESS
    a.status, a.assigned_to_name, a.assigned_to_email, a.assigned_at = "assigned", data.employee_name, email, utcnow()
    a.software = list(dict.fromkeys([*base_sw, *data.software]))
    a.access = list(dict.fromkeys([*base_ac, *data.access]))
    a.idempotency_key = idempotency_key
    _audit(db, actor, "asset.assign", a.tag, {"to": email, "profile": data.profile})
    db.commit()
    return a, True


def _local_part(full_name: str) -> str:
    import unicodedata

    plain = unicodedata.normalize("NFKD", full_name).encode("ascii", "ignore").decode().lower()
    parts = [p for p in "".join(ch if ch.isalnum() or ch == " " else " " for ch in plain).split() if p]
    if not parts:
        raise ServiceError(422, "bad_name", "The name has no letters to build an email address from.")
    return ".".join([parts[0], parts[-1]] if len(parts) > 1 else parts)


def create_account(db: Session, data: AccountIn, *, actor: str, idempotency_key: str | None = None
                   ) -> tuple[CompanyAccount, bool]:
    """Record a company account (firstname.lastname@domain) in the IT directory. A taken address gets a number."""
    if idempotency_key:
        prior = db.scalar(select(CompanyAccount).where(CompanyAccount.idempotency_key == idempotency_key))
        if prior is not None:
            return prior, False
    personal = str(data.personal_email).lower() if data.personal_email else ""
    if personal:
        same = db.scalar(select(CompanyAccount).where(CompanyAccount.personal_email == personal))
        if same is not None:
            return same, False
    local, domain = _local_part(data.full_name), data.domain.lower()
    email, n = f"{local}@{domain}", 1
    while db.scalar(select(CompanyAccount.id).where(CompanyAccount.email == email)) is not None:
        n += 1
        email = f"{local}{n}@{domain}"
    base_ac = DEV_ACCESS if data.profile == "developer" else STANDARD_ACCESS
    c = CompanyAccount(email=email, full_name=data.full_name, personal_email=personal, department=data.department,
                       job_title=data.job_title, status="mailbox_pending",
                       access=list(dict.fromkeys([*base_ac, *data.access])), idempotency_key=idempotency_key)
    db.add(c)
    _audit(db, actor, "account.create", email, {"name": data.full_name})
    db.commit()
    return c, True


def list_accounts(db: Session, *, q: str = "") -> list[CompanyAccount]:
    stmt = select(CompanyAccount).order_by(CompanyAccount.created_at.desc())
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(func.lower(CompanyAccount.full_name).like(like) | func.lower(CompanyAccount.email).like(like)
                          | func.lower(CompanyAccount.personal_email).like(like))
    return list(db.scalars(stmt))
