"""In-process tools (catalog server "core"): HR workflows, document operations (auto-filing, policy
acknowledgement) and finance operations (purchase requests, advances, tax invoices, salary certificates) run
inside AgentsMind, not behind MCP."""
from __future__ import annotations

from typing import Any


def _run_workflow(args: dict[str, Any], key: str) -> dict[str, Any]:
    from ..db.session import SessionLocal
    from .workflows import run

    with SessionLocal() as db:
        return run(db, args, key or "no-key")


def _in_session(fn):
    """An executor that opens its own database session (core tools run outside the request's session)."""
    def run(args: dict[str, Any], key: str) -> dict[str, Any]:
        from ..db.session import SessionLocal

        with SessionLocal() as db:
            return fn(db, args, key or "no-key")
    return run


def register_core_executors() -> list[str]:
    from ..agents.gateway import register_executor
    from ..documents import service as D
    from ..finance import service as F

    tools = {"hr_run_workflow": _run_workflow,
             "documents_file": _in_session(D.run_file),
             "documents_policy_send": _in_session(D.run_policy_send),
             "documents_policy_remind": _in_session(D.run_policy_remind),
             "finance_purchase_submit": _in_session(F.run_purchase_submit),
             "finance_purchase_decide": _in_session(F.run_purchase_decide),
             "finance_purchase_order": _in_session(F.run_purchase_order),
             "finance_advance_create": _in_session(F.run_advance),
             "finance_invoice_create": _in_session(F.run_invoice),
             "finance_certificates_issue": _in_session(F.run_certificates)}
    for name, fn in tools.items():
        register_executor(name, fn)
    return list(tools)
