"""Document and finance operations: filed documents, policy acknowledgements, purchase requests, salary
advances, tax invoices and salary (tax) certificates."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, UTCDateTime


class EmployeeDocument(TimestampMixin, Base):
    """A document on someone's file (CNIC copy, degree, CV, contract ...) or one filed in Drive."""
    __tablename__ = "doc_employee_documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("hr_employees.id", ondelete="CASCADE"), index=True)
    person_name: Mapped[str] = mapped_column(String(200), default="", index=True, nullable=False)
    doc_type: Mapped[str] = mapped_column(String(40), index=True, nullable=False)  # cnic, degree, cv, contract ...
    title: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    folder: Mapped[str] = mapped_column(String(300), default="", nullable=False)  # Drive folder path
    drive_file_id: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    drive_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    web_link: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    original_name: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    source: Mapped[str] = mapped_column(String(20), default="upload", nullable=False)  # upload | hr | drive
    confidence: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    filed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class PolicyCampaign(TimestampMixin, Base):
    """One policy sent to staff for acknowledgement."""
    __tablename__ = "doc_policy_campaigns"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_key: Mapped[str] = mapped_column(String(120), default="", index=True, nullable=False)  # approval replay
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    drive_file_id: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    drive_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    pdf_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class PolicyAck(Base):
    __tablename__ = "doc_policy_acks"
    __table_args__ = (UniqueConstraint("campaign_id", "email"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("doc_policy_campaigns.id", ondelete="CASCADE"), index=True,
                                             nullable=False)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("hr_employees.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    ack_ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    reminders: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_reminded_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class PurchaseRequest(TimestampMixin, Base):
    __tablename__ = "fin_purchase_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_key: Mapped[str] = mapped_column(String(120), default="", index=True, nullable=False)  # approval replay
    number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)  # PR-2026-0001
    department: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    item: Mapped[str] = mapped_column(String(300), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[float] = mapped_column(Float, nullable=False)
    total: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="PKR", nullable=False)
    justification: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # submitted -> finance_approved (waiting for admin, large requests) -> approved -> ordered; or rejected
    status: Mapped[str] = mapped_column(String(20), default="submitted", index=True, nullable=False)
    requested_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    requested_by_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    budget: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # the check at submission
    approvals: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)  # who decided what
    vendor: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    order_ref: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    ordered_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class SalaryAdvance(TimestampMixin, Base):
    __tablename__ = "fin_salary_advances"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_key: Mapped[str] = mapped_column(String(120), default="", index=True, nullable=False)  # approval replay
    number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)  # ADV-2026-0001
    employee_id: Mapped[int] = mapped_column(ForeignKey("hr_employees.id", ondelete="CASCADE"), index=True,
                                             nullable=False)
    kind: Mapped[str] = mapped_column(String(10), default="advance", nullable=False)  # advance | loan
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    months: Mapped[int] = mapped_column(Integer, nullable=False)
    schedule: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)  # [{month, amount}]
    status: Mapped[str] = mapped_column(String(20), default="active", index=True, nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    approved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class TaxInvoice(TimestampMixin, Base):
    __tablename__ = "fin_tax_invoices"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_key: Mapped[str] = mapped_column(String(120), default="", index=True, nullable=False)  # approval replay
    number: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)  # INV-2026-0001
    client_name: Mapped[str] = mapped_column(String(200), nullable=False)
    client_ntn: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    client_address: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)  # value excluding sales tax
    tax_rate: Mapped[float] = mapped_column(Float, nullable=False)
    tax: Mapped[float] = mapped_column(Float, nullable=False)
    total: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="PKR", nullable=False)
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)
    pdf_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class TaxCertificate(TimestampMixin, Base):
    __tablename__ = "fin_tax_certificates"
    __table_args__ = (UniqueConstraint("employee_id", "tax_year"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)  # SC-2027-0001
    employee_id: Mapped[int] = mapped_column(ForeignKey("hr_employees.id", ondelete="CASCADE"), index=True,
                                             nullable=False)
    tax_year: Mapped[int] = mapped_column(Integer, index=True, nullable=False)  # 2027 = 1 July 2026 to 30 June 2027
    salary: Mapped[float] = mapped_column(Float, nullable=False)
    tax: Mapped[float] = mapped_column(Float, nullable=False)
    months: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    basis: Mapped[str] = mapped_column(String(20), default="payroll", nullable=False)  # payroll | projected | mixed
    pdf_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    emailed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
