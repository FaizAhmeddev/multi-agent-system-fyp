"""HR settings with defaults: company profile, leave policy, payroll rules and checklist templates.

Everything here is editable in HR > Settings and stored in the hr_settings table. The
defaults follow common practice in Karachi (Sindh, Pakistan). Income tax uses the FBR salaried
slabs for the tax year named in `tax_year` (with the law they come from); HR must update them
when a new Finance Act changes them. Other statutory amounts that change every year (EOBI and
SESSI) default to 0 and HR sets them, so no figure is invented.
"""
from __future__ import annotations

import copy
from typing import Any


class HRError(Exception):
    """A message that is safe to show the user."""

DEFAULTS: dict[str, Any] = {
    "company": {
        "name": "",
        "address": "",
        "city": "Karachi",
        "phone": "",
        "email": "",
        "website": "",
        "signatory_name": "",
        "signatory_title": "Head of Human Resources",
    },
    "recruitment": {
        "candidate_city": "Karachi",
        "city_aliases": ["karachi", "khi"],
        # Karachi areas, so a CV that names only the area still counts as Karachi
        "areas": ["gulshan", "gulistan-e-johar", "gulistan e johar", "johar", "clifton", "dha", "defence", "saddar",
                  "nazimabad", "north nazimabad", "north karachi", "korangi", "malir", "landhi", "pechs", "bahadurabad",
                  "federal b area", "fb area", "gulberg", "orangi", "lyari", "kemari", "shah faisal", "surjani",
                  "scheme 33", "bahria town karachi", "tariq road", "garden", "lines area", "jamshed road",
                  "model colony", "malir cantt", "saadi town", "buffer zone", "new karachi", "baldia", "site area"],
        # Off by default: every CV is screened wherever the candidate lives. On: only candidate_city is screened.
        # A city in the request ("Python developers in Lahore", "Karachi only") filters that one search either way.
        "location_filter": False,
        "include_unknown_location": True,  # with the filter on: CVs without a city are screened, marked "not stated"
        "gmail_query": "(cv OR resume OR \"curriculum vitae\" OR application) newer_than:90d",
    },
    "work": {
        "weekend": [5, 6],  # Monday=0 ... Saturday=5, Sunday=6
        "office_start": "09:00",
        "late_after": "09:15",
        "office_end": "18:00",
        "holidays": [],  # ISO dates
    },
    "leave": {
        # days per calendar year; pro-rated for joiners during the year
        "annual": 14,
        "casual": 10,
        "sick": 8,
        "unpaid": 0,  # no limit; always deducted
        "maternity": 90,
        "paternity": 3,
        "carry_forward_annual": 0,
        "encash_annual_on_exit": True,
    },
    "payroll": {
        "currency": "PKR",
        "pay_day": 1,  # day of the next month
        "days_basis": "calendar",  # calendar | 30 | working: per-day rate for deductions
        "deduct_absent_without_leave": True,
        "eobi_employee_amount": 0,  # fixed monthly amount set by HR (rates change yearly)
        # Income tax: "fbr_slabs" (default), "percent" (flat tax_withholding_percent) or "none".
        # A flat percent saved by HR before slabs existed keeps working: percent > 0 wins when tax_mode is not set.
        "tax_mode": "",
        "tax_withholding_percent": 0,
        "tax_year": "Tax year 2027 (1 July 2026 to 30 June 2027), Finance Act 2026, salaried individuals",
        # [annual income up to (null = no limit), fixed tax, rate % on the part above `over`, over]
        "tax_slabs": [
            [600000, 0, 0, 0],
            [1200000, 0, 1, 600000],
            [2200000, 6000, 11, 1200000],
            [3200000, 116000, 20, 2200000],
            [4100000, 316000, 25, 3200000],
            [5600000, 541000, 29, 4100000],
            [7000000, 976000, 32, 5600000],
            [None, 1424000, 35, 7000000],
        ],
        # How a gross monthly salary from an offer is shown as basic + allowances (common Pakistani split:
        # house rent 45% and utilities 10% of basic). All parts are treated as taxable salary.
        "house_rent_pct_of_basic": 45,
        "utilities_pct_of_basic": 10,
        "probation_months": 3,
        "notice_days": 30,
    },
    "onboarding": [
        # key, title, owner, due (days relative to joining), automated action
        {"key": "offer_letter", "title": "Offer letter issued", "owner": "hr", "due": -14, "action": "offer_letter"},
        {"key": "offer_accepted", "title": "Signed offer received", "owner": "employee", "due": -7},
        {"key": "contract", "title": "Employment contract generated and signed", "owner": "hr", "due": 0,
         "action": "contract"},
        {"key": "documents", "title": "Documents collected: CNIC copy, degrees, experience letters, photographs",
         "owner": "employee", "due": 0},
        {"key": "bank_details", "title": "Bank account details for salary received", "owner": "employee", "due": 0},
        {"key": "it_setup", "title": "IT: laptop, company email and system access ready", "owner": "it", "due": -2,
         "action": "it_ticket"},
        {"key": "payroll", "title": "Added to payroll (Finance Portal)", "owner": "hr", "due": 0,
         "action": "payroll_enroll"},
        {"key": "welcome", "title": "Welcome email with onboarding letter sent", "owner": "hr", "due": -3,
         "action": "welcome_email"},
        {"key": "whatsapp", "title": "WhatsApp welcome message sent", "owner": "hr", "due": -1,
         "action": "whatsapp"},
        {"key": "record", "title": "New joiner recorded in the HR sheet", "owner": "hr", "due": 0,
         "action": "sheet_record"},
        {"key": "buddy", "title": "Buddy assigned", "owner": "manager", "due": 0},
        {"key": "probation_review", "title": "Probation review meeting scheduled", "owner": "hr", "due": 85,
         "action": "probation_event"},
    ],
    "induction": [
        {"key": "orientation", "title": "Day 1: welcome and orientation", "day": 0, "time": "10:00", "minutes": 60},
        {"key": "policies", "title": "HR policies and code of conduct session", "day": 0, "time": "12:00",
         "minutes": 45},
        {"key": "it_induction", "title": "IT systems induction", "day": 0, "time": "15:00", "minutes": 45},
        {"key": "department", "title": "Department introduction with the manager", "day": 1, "time": "11:00",
         "minutes": 60},
        {"key": "week1_checkin", "title": "Week 1 check-in with HR", "day": 4, "time": "16:00", "minutes": 30},
    ],
    "documents": {
        # what every employee's file must hold (missing documents check, document vault)
        "required": [
            {"type": "cnic", "title": "CNIC copy"},
            {"type": "degree", "title": "Degree / educational certificates"},
            {"type": "experience", "title": "Experience letters"},
            {"type": "photo", "title": "Passport-size photograph"},
            {"type": "bank", "title": "Bank account details"},
            {"type": "contract", "title": "Signed employment contract"},
        ],
        # where auto-filing puts each kind of document in Drive ({name} = the person)
        "folders": {
            "invoice": "Finance/Invoices",
            "receipt": "Finance/Receipts",
            "cv": "HR/CVs",
            "contract": "HR/Employee Documents/{name}",
            "offer_letter": "HR/Employee Documents/{name}",
            "cnic": "HR/Employee Documents/{name}",
            "degree": "HR/Employee Documents/{name}",
            "experience": "HR/Employee Documents/{name}",
            "photo": "HR/Employee Documents/{name}",
            "bank": "HR/Employee Documents/{name}",
            "policy": "Policies",
            "other": "Unsorted",
        },
        "policy_ack_days": 7,  # acknowledge within this many days; reminders after that
    },
    "finance": {
        "company_ntn": "",  # National Tax Number, printed on tax invoices and salary certificates
        "company_strn": "",  # Sales Tax Registration Number
        "sales_tax_percent": 18,  # Sindh/Federal standard rate on most taxable supplies
        "invoice_prefix": "INV",
        "payment_terms_days": 30,
        # purchase requests: Finance approves; above this amount an admin must approve as well
        "admin_approval_above": 250000,
        # yearly purchase budgets by department (PKR, fiscal year July-June); 0 or missing = no budget set
        "budgets": {"IT": 1500000, "HR": 400000, "Finance": 300000, "Engineering": 1000000, "Operations": 600000,
                    "Sales": 500000, "Marketing": 800000, "Administration": 400000},
        "advance_max_months": 12,
        "advance_max_multiple_of_salary": 2,  # an advance or loan may be at most this many months' gross salary
    },
    "compliance": [
        {"key": "contract_signed", "title": "Employment contract signed", "due": 0},
        {"key": "cnic_copy", "title": "CNIC copy on file (verified with the original)", "due": 0},
        {"key": "education_verified", "title": "Educational documents verified", "due": 30},
        {"key": "experience_verified", "title": "Previous experience letters verified", "due": 30},
        {"key": "eobi", "title": "EOBI registration", "due": 30},
        {"key": "sessi", "title": "SESSI (Sindh Employees' Social Security) registration", "due": 30},
        {"key": "tax", "title": "Income tax details (NTN or CNIC) recorded for withholding", "due": 30},
        {"key": "nda", "title": "Confidentiality agreement signed", "due": 0},
        {"key": "policy_ack", "title": "HR policy handbook and code of conduct acknowledged", "due": 7},
        {"key": "emergency_contact", "title": "Emergency contact recorded", "due": 7},
        {"key": "medical", "title": "Medical / group insurance enrolment", "due": 30},
    ],
    "separation": [
        {"key": "resignation_letter", "title": "Resignation acceptance letter issued", "owner": "hr", "due": -25,
         "action": "resignation_acceptance"},
        {"key": "handover", "title": "Work handover completed", "owner": "manager", "due": -1},
        {"key": "assets", "title": "Company assets returned (laptop, ID card, access card)", "owner": "it", "due": 0,
         "action": "it_offboarding"},
        {"key": "access", "title": "Email and system access removed", "owner": "it", "due": 0},
        {"key": "exit_interview", "title": "Exit interview", "owner": "hr", "due": -2, "action": "exit_interview"},
        {"key": "settlement", "title": "Final settlement calculated and approved", "owner": "hr", "due": 5},
        {"key": "payroll_exit", "title": "Removed from payroll (Finance Portal)", "owner": "hr", "due": 5,
         "action": "payroll_exit"},
        {"key": "final_letter", "title": "Final settlement letter and experience certificate issued", "owner": "hr",
         "due": 7, "action": "final_letters"},
        {"key": "record", "title": "Separation recorded in the HR sheet", "owner": "hr", "due": 0,
         "action": "sheet_record"},
    ],
}

LEAVE_TYPES = ("annual", "casual", "sick", "unpaid", "maternity", "paternity")
SHEET_PURPOSES = ("employees", "new_joiners", "attendance", "leave", "payroll", "separations", "compliance",
                  "candidates", "other")


def merged(stored: dict[str, Any] | None) -> dict[str, Any]:
    """Defaults overlaid with what HR saved (one level deep for dict sections)."""
    out = copy.deepcopy(DEFAULTS)
    for k, v in (stored or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        elif v is not None:
            out[k] = v
    return out


def company_ready(s: dict[str, Any]) -> list[str]:
    """Company details still missing for letters."""
    c = s["company"]
    return [label for key, label in (("name", "company name"), ("address", "company address"),
                                     ("signatory_name", "HR signatory name")) if not str(c.get(key, "")).strip()]
