"""Departments, roles and who may use what. Enforced in code, never only in prompts."""
from __future__ import annotations

from dataclasses import dataclass

STAFF_ROLES = frozenset({"hr", "it", "finance", "documents", "employee"})


@dataclass(frozen=True)
class Department:
    slug: str
    name: str
    description: str
    roles: frozenset[str]  # roles that may open the department workspace (admin always may)


DEPARTMENTS: dict[str, Department] = {
    d.slug: d
    for d in (
        Department("hr", "HR", "Candidates, CV screening, onboarding and HR policy.", frozenset({"hr"})),
        Department("it", "IT", "Support tickets, status workflow and SLAs.", frozenset({"it"})),
        Department("finance", "Finance", "People records, payroll summary and payments.", frozenset({"finance"})),
        Department("documents", "Documents", "Search, summarize and ask questions about company files.",
                   frozenset({"documents"})),
        # The company mailbox and calendar: administrators only (staff use email and calendar through the
        # Assistant, where every send is an approval card).
        Department("communications", "Communications", "Inbox, reply drafts and calendar.", frozenset()),
    )
}


# The department each agent works for. A request from someone outside that department (HR raising an IT
# ticket from the Assistant) is approved by an administrator, not by the person who asked.
AGENT_DEPARTMENT_ROLES = {"hr": {"hr"}, "it": {"it"}, "finance": {"finance"},
                          "documents": {"documents", "hr"}}  # HR files and tracks employee documents itself


# Requests whose own workflow already has the department's approvals (a purchase request goes through the
# budget and approval chain) or that only touch the requester's own item (a comment on their own ticket).
SELF_CONFIRMED = frozenset({"finance_purchase_submit", "it_add_comment"})


def approver_for(user_roles, agent: str, tool: str = "", tool_roles: frozenset[str] | None = None) -> str:
    """'' when the requester decides their own approval card, 'admin' when an administrator must.

    An administrator decides when someone outside a department asks that department's agent for something
    every employee may ask for (HR raising an IT ticket). Using a power the requester's own role has
    (HR approving a salary advance through the Finance agent) stays with the requester."""
    roles = set(user_roles)
    dept = AGENT_DEPARTMENT_ROLES.get(agent)
    if "admin" in roles or dept is None or roles & dept or tool in SELF_CONFIRMED:
        return ""
    if tool_roles is not None and not STAFF_ROLES <= set(tool_roles):
        return ""  # a tool only some roles have, and this user has one of them
    return "admin"


def has_any(user_roles: list[str] | tuple[str, ...] | set[str], allowed: frozenset[str]) -> bool:
    roles = set(user_roles)
    return "admin" in roles or bool(roles & allowed)


def can_open_department(user_roles, slug: str) -> bool:
    d = DEPARTMENTS.get(slug)
    return d is not None and has_any(user_roles, d.roles)


def department_denial_reason(slug: str) -> str:
    d = DEPARTMENTS[slug]
    names = ", ".join(sorted(d.roles))
    return f"{d.name} is available to these roles: {names}. Ask an administrator if you need access."
