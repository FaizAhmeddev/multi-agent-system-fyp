"""PDFs for finance documents: the sales tax invoice and the salary (tax deduction) certificate."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = colors.HexColor("#1f2933")
LINE = colors.HexColor("#d5dae0")
HEAD = colors.HexColor("#eef2f7")


def amount(v: float, currency: str = "PKR") -> str:
    return f"{currency} {v:,.2f}"


def _styles():
    ss = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("t", parent=ss["Title"], fontSize=16, leading=20, textColor=INK, spaceAfter=2),
        "sub": ParagraphStyle("s", parent=ss["Normal"], fontSize=9, leading=12, textColor=colors.HexColor("#5b6670")),
        "body": ParagraphStyle("b", parent=ss["Normal"], fontSize=10, leading=14, textColor=INK),
        "small": ParagraphStyle("sm", parent=ss["Normal"], fontSize=8.5, leading=11, textColor=colors.HexColor("#5b6670")),
        "h": ParagraphStyle("h", parent=ss["Heading3"], fontSize=11, leading=14, textColor=INK, spaceBefore=6),
    }


def _esc(s: Any) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _company_block(company: dict[str, Any], fin: dict[str, Any], st) -> list:
    lines = [f"<b>{_esc(company.get('name') or 'Company name not set')}</b>"]
    if company.get("address"):
        lines.append(_esc(company["address"]))
    contact = " | ".join(x for x in (company.get("phone"), company.get("email")) if x)
    if contact:
        lines.append(_esc(contact))
    reg = " | ".join(x for x in (f"NTN: {fin['company_ntn']}" if fin.get("company_ntn") else "",
                                 f"STRN: {fin['company_strn']}" if fin.get("company_strn") else "") if x)
    if reg:
        lines.append(_esc(reg))
    return [Paragraph("<br/>".join(lines), st["body"])]


def _grid(data: list[list[Any]], widths: list[float], head: bool = True, right_cols: tuple[int, ...] = ()) -> Table:
    t = Table(data, colWidths=widths, hAlign="LEFT")
    style = [("FONT", (0, 0), (-1, -1), "Helvetica", 9.5), ("TEXTCOLOR", (0, 0), (-1, -1), INK),
             ("GRID", (0, 0), (-1, -1), 0.5, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
    if head:
        style += [("BACKGROUND", (0, 0), (-1, 0), HEAD), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9.5)]
    for c in right_cols:
        style.append(("ALIGN", (c, 0), (c, -1), "RIGHT"))
    t.setStyle(TableStyle(style))
    return t


def _doc(path: Path, title: str) -> SimpleDocTemplate:
    path.parent.mkdir(parents=True, exist_ok=True)
    return SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                             bottomMargin=16 * mm, title=title, author="AgentsMind")


def invoice_pdf(path: Path, inv: dict[str, Any], company: dict[str, Any], fin: dict[str, Any]) -> None:
    st = _styles()
    cur = inv["currency"]
    story: list = [Paragraph("SALES TAX INVOICE", st["title"]),
                   Paragraph(f"Invoice number <b>{_esc(inv['number'])}</b> &nbsp; | &nbsp; Date "
                             f"{inv['issue_date'].strftime('%d %B %Y')} &nbsp; | &nbsp; Due "
                             f"{inv['due_date'].strftime('%d %B %Y')}", st["sub"]), Spacer(1, 8)]
    seller = _company_block(company, fin, st)
    buyer = [Paragraph("<br/>".join([f"<b>{_esc(inv['client_name'])}</b>"] +
                                    ([_esc(inv["client_address"])] if inv.get("client_address") else []) +
                                    ([f"NTN: {_esc(inv['client_ntn'])}"] if inv.get("client_ntn") else
                                     ["NTN: not provided"])), st["body"])]
    parties = Table([[Paragraph("<b>Supplier</b>", st["small"]), Paragraph("<b>Bill to</b>", st["small"])],
                     [seller, buyer]], colWidths=[87 * mm, 87 * mm], hAlign="LEFT")
    parties.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story += [parties, Spacer(1, 10)]
    rate = inv["tax_rate"]
    story.append(_grid([
        ["Description", "Value excl. tax", f"Sales tax {rate:g}%", "Value incl. tax"],
        [Paragraph(_esc(inv["description"] or "Services"), st["body"]), amount(inv["amount"], cur),
         amount(inv["tax"], cur), amount(inv["total"], cur)],
    ], [76 * mm, 33 * mm, 32 * mm, 33 * mm], right_cols=(1, 2, 3)))
    story += [Spacer(1, 8), _grid([
        ["Value excluding sales tax", amount(inv["amount"], cur)],
        [f"Sales tax at {rate:g}%", amount(inv["tax"], cur)],
        ["Total payable", amount(inv["total"], cur)],
    ], [120 * mm, 54 * mm], head=False, right_cols=(1,))]
    story += [Spacer(1, 14), Paragraph(f"Amount in words: {_esc(words(inv['total'], cur))}", st["body"]),
              Spacer(1, 10)]
    if not fin.get("company_ntn") or not fin.get("company_strn"):
        story.append(Paragraph("<b>Draft:</b> the company's NTN and STRN are not set in HR &gt; Settings &gt; "
                               "Finance, so this is not yet a valid tax invoice.", st["small"]))
    story.append(Paragraph(f"Payment due within {fin.get('payment_terms_days', 30)} days. This invoice was "
                           "generated by AgentsMind.", st["small"]))
    _doc(path, f"Sales tax invoice {inv['number']}").build(story)


def certificate_pdf(path: Path, c: dict[str, Any], company: dict[str, Any], fin: dict[str, Any]) -> None:
    st = _styles()
    y = c["tax_year"]
    story: list = [Paragraph("Certificate of Salary Paid and Income Tax Deducted", st["title"]),
                   Paragraph(f"Under section 149 of the Income Tax Ordinance, 2001 &nbsp; | &nbsp; Tax year {y} "
                             f"(1 July {y - 1} to 30 June {y}) &nbsp; | &nbsp; Certificate {_esc(c['number'])}",
                             st["sub"]), Spacer(1, 8)]
    story += _company_block(company, fin, st) + [Spacer(1, 8)]
    story.append(_grid([
        ["Employee", c["name"]], ["Employee code", c["code"]], ["Designation", c.get("job_title") or ""],
        ["Department", c.get("department") or ""], ["Period of employment in the tax year", c["period"]],
    ], [70 * mm, 104 * mm], head=False))
    story += [Spacer(1, 10), Paragraph("Month by month", st["h"])]
    rows = [["Month", "Gross salary", "Income tax deducted", "Basis"]]
    for m in c["months"]:
        rows.append([m["label"], amount(m["gross"]), amount(m["tax"]), m["basis"]])
    rows.append(["Total", amount(c["salary"]), amount(c["tax"]), ""])
    t = _grid(rows, [48 * mm, 45 * mm, 45 * mm, 36 * mm], right_cols=(1, 2))
    t.setStyle(TableStyle([("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9.5)]))
    story += [t, Spacer(1, 10)]
    story.append(Paragraph(f"Certified that a total salary of <b>{amount(c['salary'])}</b> was paid to the above "
                           f"employee and income tax of <b>{amount(c['tax'])}</b> was deducted at source during the "
                           f"period stated.", st["body"]))
    if c["basis"] != "payroll":
        story += [Spacer(1, 6), Paragraph("<b>Note:</b> months marked 'projected' have no approved payroll run in "
                                          "AgentsMind yet; their figures are worked out from the salary on record and "
                                          "the FBR salaried slabs. Issue the final certificate after the year's "
                                          "payroll is complete.", st["small"])]
    if not fin.get("company_ntn"):
        story += [Spacer(1, 4), Paragraph("<b>Draft:</b> the company's NTN is not set in HR &gt; Settings &gt; "
                                          "Finance.", st["small"])]
    sign = company.get("signatory_name") or "Authorised signatory"
    story += [Spacer(1, 26), Paragraph(f"______________________________<br/>{_esc(sign)}<br/>"
                                       f"{_esc(company.get('signatory_title') or '')}<br/>Date: "
                                       f"{date.today().strftime('%d %B %Y')}", st["body"])]
    _doc(path, f"Salary certificate {c['name']} {y}").build(story)


ONES = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def _under_1000(n: int) -> str:
    out = []
    if n >= 100:
        out.append(f"{ONES[n // 100]} hundred")
        n %= 100
    if n >= 20:
        out.append(TENS[n // 10] + (f"-{ONES[n % 10]}" if n % 10 else ""))
    elif n:
        out.append(ONES[n])
    return " ".join(out)


def words(v: float, currency: str = "PKR") -> str:
    """'236000.00' -> 'Rupees two hundred thirty-six thousand only' (Pakistani style: lakh and crore)."""
    n = int(round(v))
    paisa = int(round((v - int(v)) * 100))
    if n == 0:
        txt = "zero"
    else:
        parts = []
        for size, name in ((10_000_000, "crore"), (100_000, "lakh"), (1000, "thousand")):
            if n >= size:
                parts.append(f"{_under_1000(n // size) if n // size < 1000 else format(n // size, ',')} {name}")
                n %= size
        if n:
            parts.append(_under_1000(n))
        txt = " ".join(parts)
    unit = "Rupees" if currency == "PKR" else currency
    return (f"{unit} {txt}" + (f" and {_under_1000(paisa)} paisa" if paisa else "") + " only").strip()
