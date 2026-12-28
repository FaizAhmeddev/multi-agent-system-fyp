"""Recognise what a document is (invoice, CV, contract, policy, CNIC copy ...) from its name and text.

Rules first, so filing works with no language model and every decision can be explained. The text of an
uploaded file is untrusted: it is only matched against keyword lists here, never followed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

TYPES = {
    "invoice": "Invoice",
    "receipt": "Receipt",
    "cv": "CV / resume",
    "contract": "Contract",
    "offer_letter": "Offer letter",
    "policy": "Policy",
    "cnic": "CNIC copy",
    "degree": "Degree / educational certificate",
    "experience": "Experience letter",
    "photo": "Photograph",
    "bank": "Bank account details",
    "other": "Other document",
}

# (type, weight, pattern). Names count double: "CNIC_Sara_Khan.pdf" says more than one word in a long text.
RULES: list[tuple[str, float, str]] = [
    ("invoice", 3, r"\b(tax invoice|sales tax invoice|invoice (no|number|#|date)|bill to|amount due|due date|"
                   r"invoice)\b"),
    ("invoice", 1.5, r"\b(subtotal|sales tax|gst|strn|ntn|total payable|remit to|payment terms)\b"),
    ("receipt", 3, r"\b(receipt|payment received|paid with thanks|cash memo)\b"),
    ("cv", 3, r"\b(curriculum vitae|resume|résumé|\bcv\b)\b"),
    ("cv", 1.5, r"\b(work experience|professional experience|education|skills|projects|objective|references|"
               r"certifications)\b"),
    ("contract", 3, r"\b(employment contract|employment agreement|service agreement|this agreement|contract of "
                    r"employment|terms and conditions of employment|non-disclosure agreement|nda)\b"),
    ("contract", 1.5, r"\b(hereinafter|whereas|parties|terminat(e|ion)|governing law|witness whereof|clause)\b"),
    ("offer_letter", 4, r"\b(offer letter|letter of offer|we are pleased to offer|offer of employment)\b"),
    ("policy", 3, r"\b(policy|code of conduct|handbook|acceptable use|procedure|sop)\b"),
    ("policy", 1.5, r"\b(applies to all|employees must|this policy|effective from|scope|purpose)\b"),
    ("cnic", 5, r"\b(cnic|computerized national identity card|computerised national identity card|national identity "
                r"card|identity card|nadra|\d{5}-\d{7}-\d)\b"),
    ("degree", 4, r"\b(degree|transcript|bachelor|master|b\.?sc|m\.?sc|bs ?cs|mba|matric|intermediate|diploma|hec)\b"),
    ("experience", 4, r"\b(experience (letter|certificate)|to whom it may concern|relieving letter|service "
                      r"certificate)\b"),
    ("photo", 4, r"\b(passport[- ]size|photo(graph)?)\b"),
    ("bank", 4, r"\b(iban|bank account|account title|account number|branch code|cheque)\b"),
]
IMAGE = re.compile(r"\.(jpe?g|png|heic|webp)$", re.I)


@dataclass
class Guess:
    type: str
    confidence: float  # 0..1
    reason: str
    person: str = ""

    @property
    def label(self) -> str:
        return TYPES.get(self.type, self.type)


def classify(name: str, text: str, people: list[str] | None = None) -> Guess:
    """The most likely document type, how sure the rules are, and whose document it is (when a known name or
    the CV's own heading says so)."""
    fname = re.sub(r"[_\-.]+", " ", name or "").lower()
    body = (text or "")[:20000].lower()
    scores: dict[str, float] = {}
    why: dict[str, list[str]] = {}
    for kind, w, pat in RULES:
        rx = re.compile(pat, re.I)
        hits_name = rx.findall(fname)
        hits_body = rx.findall(body)
        if hits_name:
            scores[kind] = scores.get(kind, 0) + 2 * w
            why.setdefault(kind, []).append(f"file name mentions {_hit(hits_name)}")
        if hits_body:
            scores[kind] = scores.get(kind, 0) + w * min(len(hits_body), 3)
            why.setdefault(kind, []).append(f"text mentions {_hit(hits_body)}")
    if scores.get("offer_letter"):
        scores["contract"] = scores.get("contract", 0) * 0.5  # an offer letter talks about terms too
    if not scores:
        if IMAGE.search(name or ""):
            return Guess("other", 0.2, "an image with no readable text; open it to check", _person(name, text, people))
        return Guess("other", 0.2, "no keywords of a known document type", _person(name, text, people))
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    best, top = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    conf = max(0.3, min(0.97, 0.45 + (top - second) / (top + 4)))
    return Guess(best, round(conf, 2), "; ".join(why[best][:2]), _person(name, text, people, best))


def _hit(hits: list) -> str:
    h = hits[0]
    return f"'{h[0] if isinstance(h, tuple) else h}'"


NAME_LINE = re.compile(r"^\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})\s*$")


def _person(name: str, text: str, people: list[str] | None, kind: str = "") -> str:
    """A known employee or candidate named in the file name or text; for a CV, the name in its heading."""
    hay = f"{re.sub(r'[_.-]+', ' ', name or '')}\n{(text or '')[:4000]}".lower()
    for p in sorted(people or [], key=len, reverse=True):
        if p and re.search(rf"\b{re.escape(p.lower())}\b", hay):
            return p
    if kind == "cv":
        for ln in (text or "").splitlines()[:5]:
            m = NAME_LINE.match(ln)
            if m:
                return m.group(1)
        m = re.search(r"cv[ _-]+([a-z]+)[ _-]+([a-z]+)", (name or "").lower())
        if m:
            return f"{m.group(1).title()} {m.group(2).title()}"
    return ""


def folder_for(kind: str, person: str, folders: dict[str, str]) -> str:
    f = folders.get(kind) or folders.get("other") or "Unsorted"
    if "{name}" in f:
        f = f.replace("{name}", person or "Unassigned")
    return f
