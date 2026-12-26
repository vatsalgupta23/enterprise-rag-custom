"""Makes the sample documents and manifest.json from facts.yaml.

Run from the api folder: uv run python ../sample-data/generate.py
Everything here is fictional. The same facts always give the same documents.
"""

import argparse
import io
import json
import random
import re
import shutil
import zlib
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import docx
import openpyxl
import pypdfium2 as pdfium
import yaml
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

HERE = Path(__file__).resolve().parent
FOLDERS = ("Quality", "Accounts", "Compliance")
FIXED_TIME = datetime(2026, 11, 1)
FOOTER = "Fictional sample document. Not a real company or product."

DOC_TYPE = {
    "coa": "test_certificate",
    "sds": "safety_data_sheet",
    "tds": "technical_data_sheet",
    "po": "purchase_order",
    "invoice": "invoice",
    "licence": "licence",
    "contract": "contract",
    "procedure": "procedure",
    "stock": "other",
}
FOLDER_OF = {
    "coa": "Quality",
    "sds": "Quality",
    "tds": "Quality",
    "po": "Accounts",
    "invoice": "Accounts",
    "licence": "Compliance",
    "contract": "Compliance",
}

type Facts = dict[str, str]


def day(value: date) -> str:
    return value.strftime("%d %b %Y")


def rupees(amount: float) -> str:
    """Indian grouping: 12,34,567.00"""
    whole, paise = f"{amount:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([*groups, tail]) + "." + paise


class Company:
    def __init__(self, slug: str, data: dict[str, Any]) -> None:
        self.slug = slug
        self.name: str = data["name"]
        self.short: str = data["short"]
        self.address: str = data["address"]
        self.gstin: str = data["gstin"]
        self.colour = colors.HexColor(data["colour"])
        self.people = data["people"]
        self.parties = data["parties"]
        self.products = data["products"]
        self.documents = data["documents"]
        first = slug == "zintara"
        self.font, self.bold = (
            ("Helvetica", "Helvetica-Bold") if first else ("Times-Roman", "Times-Bold")
        )
        self.centred = not first

    def party(self, doc: dict[str, Any]) -> str:
        return self.parties[doc["party"]]["variant" if doc.get("variant") else "name"]


# --- PDF building blocks -----------------------------------------------------------------------


class Page:
    """Collects the parts of one PDF in a company's house style."""

    def __init__(self, company: Company) -> None:
        self.c = company
        size = 9.5 if company.font == "Helvetica" else 10.5
        self.body = ParagraphStyle("body", fontName=company.font, fontSize=size, leading=size * 1.4)
        self.head = ParagraphStyle(
            "head", self.body, fontName=company.bold, fontSize=size + 1.5, spaceBefore=9,
            spaceAfter=3, textColor=company.colour, keepWithNext=1,
        )
        self.cell = ParagraphStyle("cell", self.body, leading=size * 1.2)
        self.cell_bold = ParagraphStyle("cellb", self.cell, fontName=company.bold)
        self.number = ParagraphStyle("num", self.cell, alignment=TA_RIGHT)
        self.parts: list[Any] = []

    def letterhead(self, title: str) -> None:
        align = TA_CENTER if self.c.centred else 0
        name = ParagraphStyle(
            "name", fontName=self.c.bold, fontSize=17, leading=21, textColor=self.c.colour,
            alignment=align,
        )
        small = ParagraphStyle("small", self.body, fontSize=8, leading=11, alignment=align)
        heading = ParagraphStyle(
            "title", fontName=self.c.bold, fontSize=13, leading=17, alignment=TA_CENTER,
            spaceBefore=10, spaceAfter=8,
        )
        rule = Table([[""]], colWidths=[174 * mm], rowHeights=[2])
        rule.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 1.2, self.c.colour)]))
        self.parts += [
            Paragraph(self.c.name, name),
            Paragraph(f"{self.c.address}<br/>GSTIN {self.c.gstin}", small),
            rule,
            Paragraph(escape(title), heading),
        ]

    def text(self, value: str) -> None:
        self.parts += [Paragraph(escape(value), self.body), Spacer(1, 4)]

    def heading(self, value: str) -> None:
        self.parts.append(Paragraph(escape(value), self.head))

    def pairs(self, rows: Iterable[tuple[str, str]]) -> None:
        data = [
            [Paragraph(escape(a), self.cell_bold), Paragraph(escape(b), self.cell)] for a, b in rows
        ]
        table = Table(data, colWidths=[52 * mm, 122 * mm])
        table.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.lightgrey),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        self.parts += [table, Spacer(1, 8)]

    def grid(self, rows: list[list[str]], widths: list[float], right: tuple[int, ...] = ()) -> None:
        header = ParagraphStyle("gridhead", self.cell_bold, textColor=colors.white)
        data = [[Paragraph(escape(v), header) for v in rows[0]]] + [
            [Paragraph(escape(v), self.number if i in right else self.cell)
             for i, v in enumerate(row)]
            for row in rows[1:]
        ]
        table = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), self.c.colour),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        self.parts += [table, Spacer(1, 8)]

    def signature(self, role: str) -> None:
        self.parts.append(KeepTogether([
            Spacer(1, 22),
            Paragraph(f"For {escape(self.c.name)}", self.body),
            Spacer(1, 16),
            Paragraph(f"{escape(role)}<br/>(sample, not signed)", self.body),
        ]))

    def build(self, title: str) -> bytes:
        out = io.BytesIO()

        def footer(page: canvas.Canvas, doc: Any) -> None:
            page.setFont(self.c.font, 7.5)
            page.setFillColor(colors.grey)
            page.drawString(18 * mm, 10 * mm, FOOTER)
            page.drawRightString(192 * mm, 10 * mm, f"Page {doc.page}")

        SimpleDocTemplate(
            out, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=14 * mm,
            bottomMargin=18 * mm, title=title, author=self.c.name, invariant=1,
        ).build(self.parts, onFirstPage=footer, onLaterPages=footer)
        return out.getvalue()


# --- One function per kind of document. Each returns the file and the facts printed in it. -------


def result_facts(product: dict[str, Any], results: list[str]) -> Facts:
    names = [test[0] for test in product["tests"]]
    keys = [re.sub(r"[^a-z]+", "_", name.lower().split(" at ")[0].split(" (")[0]) for name in names]
    keys = [key.replace("ph_of_solution", "ph").strip("_") for key in keys]
    return dict(zip(keys, results, strict=True))


def coa_head(company: Company, doc: dict[str, Any]) -> tuple[list[tuple[str, str]], Facts]:
    product = company.products[doc["product"]]
    rows = [("Certificate no.", doc["number"]), ("Product", product["name"])]
    if "batch" in doc:
        rows.append(("Batch no.", doc["batch"]))
    rows += [
        ("Customer", company.party(doc)),
        ("Date of issue", day(doc["issued"])),
        ("Retest date", day(doc["retest"])),
    ]
    facts = {
        "number": doc["number"],
        "product": product["name"],
        "party": company.party(doc),
        "issued": day(doc["issued"]),
        "retest": day(doc["retest"]),
        **result_facts(product, doc["results"]),
    }
    return rows, facts


def coa(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    product = company.products[doc["product"]]
    page = Page(company)
    page.letterhead("CERTIFICATE OF ANALYSIS" if company.short == "ZDC" else "Test Certificate")
    rows, facts = coa_head(company, doc)
    page.pairs(rows)
    if "note" in doc:
        page.text(doc["note"])
        facts["note"] = doc["note"]
    table = [["Test", "Method", "Limit", "Result"]]
    table += [[*test, value] for test, value in zip(product["tests"], doc["results"], strict=True)]
    page.grid(table, [52, 42, 46, 34])
    if "batch" in doc:
        page.text("The batch meets the limits above and is released for dispatch.")
    else:
        page.text("The material meets the limits above. Batch number to be confirmed by stores.")
    if drums := doc.get("drums"):
        names = [test[0] for test in product["tests"][:2]]
        page.heading("Results for each drum")
        lines = [["Drum", *names, "Remark"]]
        low = [float(value.split()[0]) for value in doc["results"][:2]]
        units = [value.split(" ", 1)[1] for value in doc["results"][:2]]
        rng = random.Random(doc["number"])  # noqa: S311 - sample data, not security
        for n in range(1, drums["count"] + 1):
            if values := drums["odd"].get(n):
                lines.append([f"Drum {n}", *values, "Held back: outside limit"])
                facts |= {"odd_drum": f"Drum {n}", "odd_drum_result": values[0]}
                continue
            step = 0.02 if low[0] > 90 else 0.1
            first = f"{low[0] + rng.randint(-3, 3) * step:.{2 if step < 0.1 else 1}f} {units[0]}"
            second = (
                f"{low[1] + rng.randint(-1, 1) * 0.01:.2f} {units[1]}"
                if low[1] < 1
                else f"{low[1] + rng.randint(-6, 6) * 10:.0f} {units[1]}"
            )
            lines.append([f"Drum {n}", first, second, "Pass"])
        page.grid(lines, [30, 44, 44, 56])
    page.signature("Quality Manager")
    return page.build(doc["number"]), facts


def sds(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    p = company.products[doc["product"]]
    page = Page(company)
    page.letterhead("SAFETY DATA SHEET")
    page.pairs([
        ("Product", p["name"]), ("Sheet no.", doc["number"]), ("Date", day(doc["issued"])),
    ])
    flammable = p["flash"] != "not flammable"
    fire = f"Flash point {p['flash']}. Keep away from sparks and flames." if flammable else (
        "The product is not flammable. It can give off heat when mixed with water."
    )
    sections = [
        ("1. Identification", [
            f"{p['name']} is supplied by {company.name} for industrial use only.",
            "Emergency contact: the shift supervisor at the address above. "
            "This sample sheet lists no phone number.",
        ]),
        ("2. Hazards", [
            fire,
            "Causes skin and eye irritation. Vapour in a closed room can cause headache.",
            "Do not swallow. Do not breathe the vapour.",
        ]),
        ("3. Composition", ["The full composition is a trade secret held by the supplier."]),
        ("4. First aid", [
            "Eyes: rinse with clean water for 15 minutes and see a doctor.",
            "Skin: take off soiled clothing and wash with soap and water.",
            "Swallowed: do not make the person vomit. Call a doctor at once.",
            "Breathed in: move the person to fresh air and keep them warm.",
        ]),
        ("5. Fire fighting", [
            f"Use {p['extinguisher']}.",
            "Cool closed drums with water from a safe distance. Wear breathing apparatus.",
        ]),
        ("6. Spills", [
            f"Soak up small spills with {p['spill']} and place in a labelled container.",
            "Stop the liquid reaching drains. Tell the safety officer about any spill over "
            "20 litres.",
        ]),
        ("7. Handling and storage", [
            f"Store {p['storage']} in the original closed container.",
            f"Shelf life is {p['shelf']} from the date of manufacture.",
            "Ground drums before pouring. Do not store with acids or strong oxidisers.",
        ]),
        ("8. Protection", [
            f"Exposure limit: {p['exposure']}.",
            f"Wear {p['gloves']}, safety goggles and a cotton apron.",
            "Use local exhaust ventilation. Where that is not possible, wear a vapour mask.",
        ]),
        ("9. Physical properties", [
            f"Boiling point: {p['boiling']}. Flash point: {p['flash']}.",
        ]),
        ("10. Stability", ["Stable under normal storage. Avoid heat above 60 °C."]),
        ("11. Health information", [
            "Repeated contact dries the skin. No long-term study is available for this "
            "sample product.",
        ]),
        ("12. Environment", ["Harmful to water life. Do not release to soil or water."]),
        ("13. Disposal", [
            "Send waste to an authorised treatment site. Do not reuse empty drums for food "
            "or water.",
        ]),
        ("14. Transport", [f"Transport number: {p['un']}.", "Secure drums upright."]),
        ("15. Rules", ["Follow the storage and labelling rules that apply at your site."]),
        ("16. Other", [f"This sheet replaces all earlier sheets for {p['name']}."]),
    ]
    for heading, lines in sections:
        page.heading(heading)
        for line in lines:
            page.text(line)
    keys = ("flash", "boiling", "gloves", "storage", "shelf", "exposure", "extinguisher", "spill")
    facts = {key: p[key] for key in keys} | {
        "number": doc["number"], "product": p["name"], "issued": day(doc["issued"]),
        "transport": p["un"],
    }
    return page.build(doc["number"]), facts


def tds_lines(company: Company, doc: dict[str, Any]) -> tuple[list[tuple[str, str]], Facts]:
    p = company.products[doc["product"]]
    lines = [
        ("Use", f"{p['name']} is made for {p['use']}."),
        ("How much to use", f"The usual amount is {p['dose']}. Try a small quantity first."),
        ("Packing", f"Supplied in a {p['pack']}."),
        ("Storage", f"Keep {p['storage']}. Shelf life is {p['shelf']}."),
    ]
    facts = {key: p[key] for key in ("use", "dose", "pack", "storage", "shelf")} | {
        "number": doc["number"], "product": p["name"], "issued": day(doc["issued"]),
    }
    return lines, facts


def tds(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    p = company.products[doc["product"]]
    page = Page(company)
    page.letterhead("TECHNICAL DATA SHEET")
    page.pairs([
        ("Product", p["name"]), ("Sheet no.", doc["number"]), ("Date", day(doc["issued"])),
    ])
    lines, facts = tds_lines(company, doc)
    for heading, text in lines:
        page.heading(heading)
        page.text(text)
    page.heading("Typical limits")
    page.grid([["Test", "Method", "Limit"], *p["tests"]], [60, 56, 58])
    if "inject" in doc:
        page.text(doc["inject"])
    return page.build(doc["number"]), facts


def tds_txt(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    p = company.products[doc["product"]]
    lines, facts = tds_lines(company, doc)
    text = [
        company.name, "TECHNICAL DATA SHEET", "", f"Product: {p['name']}",
        f"Sheet no.: {doc['number']}", f"Date: {day(doc['issued'])}", "",
    ]
    for heading, body in lines:
        text += [heading.upper(), body, ""]
    text += ["TYPICAL LIMITS", *(f"{t[0]} ({t[1]}): {t[2]}" for t in p["tests"]), "", FOOTER, ""]
    return "\n".join(text).encode(), facts


def word(company: Company, title: str) -> Any:
    file = docx.Document()
    properties = file.core_properties
    properties.author, properties.title = company.name, title
    properties.created = properties.modified = FIXED_TIME
    file.add_heading(company.name, 1)
    file.add_paragraph(company.address)
    file.add_heading(title, 2)
    return file


def word_table(file: Any, rows: list[list[str]]) -> None:
    table = file.add_table(rows=0, cols=len(rows[0]), style="Table Grid")
    for row in rows:
        for cell, value in zip(table.add_row().cells, row, strict=True):
            cell.text = value


def word_bytes(file: Any) -> bytes:
    file.add_paragraph(FOOTER)
    out = io.BytesIO()
    file.save(out)
    return out.getvalue()


def tds_docx(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    p = company.products[doc["product"]]
    file = word(company, "Technical Data Sheet")
    lines, facts = tds_lines(company, doc)
    word_table(file, [
        ["Product", p["name"]], ["Sheet no.", doc["number"]], ["Date", day(doc["issued"])],
    ])
    for heading, text in lines:
        file.add_heading(heading, 3)
        file.add_paragraph(text)
    file.add_heading("Typical limits", 3)
    word_table(file, [["Test", "Method", "Limit"], *p["tests"]])
    return word_bytes(file), facts


def order_lines(company: Company, doc: dict[str, Any]) -> tuple[list[list[str]], float]:
    rows, total = [], 0.0
    for key, quantity, rate in doc["lines"]:
        p = company.products[key]
        amount = quantity * rate
        total += amount
        rows.append([p["name"], p["pack"], str(quantity), rupees(rate), rupees(amount)])
    return rows, total


LINE_HEAD = ["Product", "Packing", "Quantity", "Rate (Rs.)", "Amount (Rs.)"]


def order_facts(company: Company, doc: dict[str, Any], total: float) -> Facts:
    facts = {
        "number": doc["number"], "party": company.party(doc), "issued": day(doc["issued"]),
        "due": day(doc["due"]), "total": rupees(total),
    }
    for n, (key, quantity, rate) in enumerate(doc["lines"], 1):
        facts |= {
            f"product_{n}": company.products[key]["name"], f"quantity_{n}": str(quantity),
            f"rate_{n}": rupees(rate),
        }
    return facts


def po(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    page = Page(company)
    # An order comes from the customer, so their name is at the top, in plain style.
    heading = ParagraphStyle("buyer", fontName=company.bold, fontSize=15, leading=20)
    page.parts += [Paragraph(escape(company.party(doc)), heading), Spacer(1, 4)]
    page.heading("PURCHASE ORDER")
    page.pairs([
        ("Order no.", doc["number"]), ("Order date", day(doc["issued"])),
        ("To", f"{company.name}, {company.address}"), ("Deliver by", day(doc["due"])),
    ])
    rows, total = order_lines(company, doc)
    page.grid([LINE_HEAD, *rows], [42, 44, 24, 30, 34], right=(2, 3, 4))
    page.text(f"Order value before tax: Rs. {rupees(total)}")
    page.text("Send a test certificate with every batch. Drums must carry the batch number.")
    page.text("Goods without a test certificate will be returned at the supplier's cost.")
    return page.build(doc["number"]), order_facts(company, doc, total)


def po_docx(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    file = docx.Document()
    file.core_properties.created = file.core_properties.modified = FIXED_TIME
    file.add_heading(company.party(doc), 1)
    file.add_heading("Purchase Order", 2)
    rows, total = order_lines(company, doc)
    word_table(file, [
        ["Order no.", doc["number"]], ["Order date", day(doc["issued"])],
        ["Supplier", company.name], ["Deliver by", day(doc["due"])],
    ])
    file.add_paragraph()
    word_table(file, [LINE_HEAD, *rows])
    file.add_paragraph(f"Order value before tax: Rs. {rupees(total)}")
    file.add_paragraph("Please confirm this order within 2 working days.")
    return word_bytes(file), order_facts(company, doc, total)


def sheet_bytes(title: str, rows: list[list[Any]], widths: list[int]) -> bytes:
    book = openpyxl.Workbook()
    book.properties.created = book.properties.modified = FIXED_TIME
    sheet = book.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    for column, width in zip("ABCDEFGH", widths, strict=False):
        sheet.column_dimensions[column].width = width
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def po_xlsx(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    rows, total = order_lines(company, doc)
    data = [
        [company.party(doc)], ["Purchase Order"], [],
        ["Order no.", doc["number"]], ["Order date", day(doc["issued"])],
        ["Supplier", company.name], ["Deliver by", day(doc["due"])], [],
        LINE_HEAD, *rows, [], ["Order value before tax", None, None, None, rupees(total)],
        [], [FOOTER],
    ]
    return sheet_bytes("Order", data, [26, 26, 12, 14, 16]), order_facts(company, doc, total)


def coa_xlsx(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    product = company.products[doc["product"]]
    head, facts = coa_head(company, doc)
    table = [[*test, value] for test, value in zip(product["tests"], doc["results"], strict=True)]
    data = [
        [company.name], ["Test Certificate"], [], *map(list, head), [],
        ["Test", "Method", "Limit", "Result"], *table, [], [FOOTER],
    ]
    return sheet_bytes("Certificate", data, [26, 22, 22, 16]), facts


def stock(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    data: list[list[Any]] = [
        [company.name], [f"Stock register {doc['number']}"],
        ["Counted on", day(doc["issued"])], [],
        ["Product", "Batch no.", "Containers in stock", "Place"],
    ]
    facts = {"number": doc["number"], "issued": day(doc["issued"])}
    for key, batch, count, place in doc["rows"]:
        data.append([company.products[key]["name"], batch, count, place])
        facts |= {f"stock_{batch}": str(count), f"place_{batch}": place}
    return sheet_bytes("Stock", [*data, [], [FOOTER]], [24, 12, 20, 14]), facts


def invoice(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    page = Page(company)
    page.letterhead("TAX INVOICE")
    page.pairs([
        ("Invoice no.", doc["number"]), ("Invoice date", day(doc["issued"])),
        ("Bill to", company.party(doc)), ("Your order", doc["po"]), ("Pay by", day(doc["due"])),
    ])
    rows, total = order_lines(company, doc)
    page.grid([LINE_HEAD, *rows], [42, 44, 24, 30, 34], right=(2, 3, 4))
    tax = total * 0.18
    page.grid(
        [["Summary", "Rs."], ["Value before tax", rupees(total)], ["GST at 18 %", rupees(tax)],
         ["Total to pay", rupees(total + tax)]],
        [60, 40], right=(1,),
    )
    page.text("Bank details are left out of this sample invoice.")
    page.signature("Accounts Officer")
    facts = order_facts(company, doc, total) | {
        "po": doc["po"], "tax": rupees(tax), "grand_total": rupees(total + tax),
    }
    return page.build(doc["number"]), facts


def licence(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    page = Page(company)
    centre = ParagraphStyle("c", fontName="Times-Bold", fontSize=16, leading=22, alignment=TA_CENTER)
    page.parts += [
        Paragraph(escape(doc["authority"]), centre), Spacer(1, 6),
        Paragraph(escape(doc["title"]), ParagraphStyle("c2", centre, fontSize=13)), Spacer(1, 10),
    ]
    page.pairs([
        ("Licence no.", doc["number"]), ("Given to", company.name), ("Site", company.address),
        ("Valid from", day(doc["issued"])), ("Valid until", day(doc["expiry"])),
        ("Limit", doc["limit"]),
    ])
    page.heading("Conditions")
    page.text("1. " + doc["condition"])
    page.text("2. This licence must be shown at the main gate where anyone can read it.")
    page.text("3. Apply for renewal at least 60 days before the last valid day.")
    page.text("4. The licence cannot be passed to another company.")
    page.text("This is a made-up licence from a made-up office.")
    facts = {
        "number": doc["number"], "party": doc["authority"], "issued": day(doc["issued"]),
        "expiry": day(doc["expiry"]), "limit": doc["limit"], "condition": doc["condition"],
        "renewal": "60 days before",
    }
    return page.build(doc["number"]), facts


def contract(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    page = Page(company)
    page.letterhead(doc["title"].upper())
    party = company.party(doc)
    page.pairs([
        ("Agreement no.", doc["number"]), ("Between", f"{company.name} and {party}"),
        ("Starts on", day(doc["issued"])), ("Ends on", day(doc["expiry"])),
    ])
    clauses = [
        ("1. Purpose", f"This agreement sets out how {company.name} (the Company) and {party} "
         "(the Partner) will work together. It covers all orders placed while it is in force."),
        ("2. Orders", "Each order must be in writing and must state the product, quantity and "
         "delivery date. An order is accepted when the receiving side confirms it in writing."),
        ("3. Minimum volume", f"The minimum volume is {doc['minimum']}, averaged over three months."),
        ("4. Prices", f"Prices are listed in the yearly price letter. They can be reviewed "
         f"{doc['price']}. A new price does not change orders already accepted."),
        ("5. Payment", f"Invoices are due within {doc['pay']} of the invoice date. Late payments "
         f"carry interest of {doc['interest']}."),
        ("6. Late delivery", f"The charge for late delivery is {doc['late']}. The total charge will "
         f"not go above {doc['cap']}."),
        ("7. Quality", "Goods must match the agreed limits. A test certificate must travel with "
         "each batch. Records of tests must be kept for at least three years."),
        ("8. Claims", f"Damage or shortage must be reported within {doc['claims']} of delivery, "
         "with photographs. Claims made later than this will not be accepted."),
        ("9. Safety", "Both sides must follow the safety data sheet of each product. Drivers must "
         "carry a copy. Any accident must be reported on the same day."),
        ("10. Confidential information", "Neither side may share the other's prices, customers or "
         "recipes. This duty continues for two years after the agreement ends."),
        ("11. Events outside control", "Neither side is responsible for delay caused by flood, "
         "fire, strike or an order of the government. The affected side must inform the other "
         "within five days and must start work again as soon as it can."),
        ("12. Insurance", "The side holding the goods must keep them insured for their full value "
         "against fire, theft and damage while they are in its care."),
        ("13. Ending the agreement", f"Either side may end this agreement with {doc['notice']} "
         "written notice. Orders already accepted must still be completed and paid for."),
        ("14. Disputes", "The two sides will first try to settle a dispute by talking. If that "
         "fails within thirty days, one arbitrator chosen by both will decide."),
        ("15. Changes", "A change to this agreement counts only when both sides sign it."),
    ]
    for heading, text in clauses:
        page.heading(heading)
        page.text(text)
    page.signature("Director")
    keys = ("pay", "interest", "late", "cap", "notice", "claims", "minimum", "price")
    facts = {key: doc[key] for key in keys} | {
        "number": doc["number"], "party": party, "issued": day(doc["issued"]),
        "expiry": day(doc["expiry"]),
    }
    return page.build(doc["number"]), facts


def procedure(company: Company, doc: dict[str, Any]) -> tuple[bytes, Facts]:
    file = word(company, doc["title"])
    word_table(file, [["No.", doc["number"]], ["Date", day(doc["issued"])]])
    for n, step in enumerate(doc["steps"], 1):
        file.add_paragraph(f"{n}. {step}")
    facts = {"number": doc["number"], "issued": day(doc["issued"]), **doc["facts"]}
    printed = "\n".join(doc["steps"])
    for value in doc["facts"].values():
        if value not in printed:
            raise ValueError(f"{doc['id']}: {value!r} is not in the steps")
    return word_bytes(file), facts


BUILDERS = {
    "coa": coa, "coa_xlsx": coa_xlsx, "sds": sds, "tds": tds, "tds_docx": tds_docx,
    "tds_txt": tds_txt, "po": po, "po_docx": po_docx, "po_xlsx": po_xlsx, "invoice": invoice,
    "licence": licence, "contract": contract, "procedure": procedure, "stock": stock,
}


# --- Making paper look scanned or photographed ---------------------------------------------------


def as_scan(pdf: bytes, style: str) -> bytes:
    """An image-only PDF, or a phone photo stored sideways with a rotation tag."""
    seed = zlib.crc32(pdf)
    with pdfium.PdfDocument(pdf) as file:
        images = [page.render(scale=150 / 72).to_pil().convert("L") for page in file]
    if style == "photo":
        return _photo(images[0], seed)
    pages = []
    for image in images:
        if style == "skewed":
            image = image.rotate(2.3, Image.Resampling.BICUBIC, fillcolor=236)
            image = image.point([min(248, int(v * 0.94 + 8)) for v in range(256)])
        else:
            image = image.filter(ImageFilter.GaussianBlur(0.7))
            noise = Image.frombytes("L", image.size, random.Random(seed).randbytes(  # noqa: S311
                image.width * image.height))
            image = Image.blend(image, noise, 0.17)
        pages.append(image)
    out = io.BytesIO()
    page = canvas.Canvas(out, pagesize=A4, invariant=1)
    for image in pages:
        data = io.BytesIO()
        image.save(data, "JPEG", quality=62)
        from reportlab.lib.utils import ImageReader

        page.drawImage(ImageReader(data), 0, 0, *A4)
        page.showPage()
    page.save()
    return out.getvalue()


def _photo(sheet: Image.Image, seed: int) -> bytes:
    width, height = sheet.size
    desk = Image.new("L", (width + 260, height + 260), 92)
    desk.paste(sheet, (130, 130))
    w, h = desk.size
    # Corners of the area that fills the photo: slightly uneven, like a tilted phone.
    corners = (62, 40, 20, h - 30, w - 44, h - 78, w - 88, 96)
    photo = desk.transform((w, h), Image.Transform.QUAD, corners, Image.Resampling.BICUBIC)
    shade = Image.linear_gradient("L").resize((w, h)).point([255 - v // 4 for v in range(256)])
    photo = Image.composite(photo, Image.new("L", (w, h), 40), shade)
    colour = Image.merge("RGB", (
        photo, photo.point([int(v * 0.97) for v in range(256)]),
        photo.point([int(v * 0.88) for v in range(256)]),
    ))
    exif = Image.Exif()
    exif[0x0112] = 6  # turn a quarter clockwise to view
    out = io.BytesIO()
    colour.rotate(90, expand=True).save(out, "JPEG", quality=70, exif=exif)
    return out.getvalue()


# --- Manifest ------------------------------------------------------------------------------------


def squeeze(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def page_of(pdf: bytes, facts: Facts) -> dict[str, int]:
    with pdfium.PdfDocument(pdf) as file:
        pages = [squeeze(page.get_textpage().get_text_bounded()) for page in file]
    found = {}
    for name, text in facts.items():
        numbers = [n for n, page in enumerate(pages, 1) if squeeze(text) in page]
        if not numbers:
            raise ValueError(f"{name}={text!r} was not printed")
        found[name] = numbers[0]
    return found


def fields(company: Company, doc: dict[str, Any], facts: Facts) -> dict[str, str | None]:
    kind = doc["kind"].split("_")[0]
    expiry = doc.get("expiry") or (doc.get("retest") if kind == "coa" else None)
    return {
        "party": facts.get("party"),
        "product": facts.get("product") or facts.get("product_1"),
        "batch_number": doc.get("batch"),
        "document_number": doc["number"],
        "issue_date": doc["issued"].isoformat(),
        "expiry_date": expiry.isoformat() if expiry else None,
    }


def generate(out: Path) -> dict[str, Any]:
    data = yaml.safe_load((HERE / "facts.yaml").read_text(encoding="utf-8"))
    companies, documents = [], []
    for slug, details in data.items():
        company = Company(slug, details)
        companies.append({
            "slug": slug, "name": company.name, "gstin": company.gstin, "folders": list(FOLDERS),
            "people": company.people,
        })
        for doc in company.documents:
            kind = doc["kind"].split("_")[0]
            content, facts = BUILDERS[doc["kind"]](company, doc)
            if "batch" in doc:
                facts["batch"] = doc["batch"]
            pages = page_of(content, facts) if doc["file"].endswith(("pdf", "jpg")) else {}
            if style := doc.get("scan"):
                content = as_scan(content, style)
            folder = doc.get("folder") or FOLDER_OF[kind]
            file = f"{slug}/{folder}/{doc['file']}"
            path = out / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            documents.append({
                "id": f"{slug}.{doc['id']}",
                "file": file,
                "company": slug,
                "folder": folder,
                "doc_type": DOC_TYPE[kind],
                "scanned": bool(style),
                "traits": doc.get("traits", []),
                "fields": fields(company, doc, facts),
                "page_facts": [
                    {"name": name, "page": pages.get(name, 1), "text": text}
                    for name, text in facts.items()
                ],
            })
    manifest = {"companies": companies, "documents": documents}
    text = json.dumps(manifest, ensure_ascii=False, indent=1) + "\n"
    (out / "manifest.json").write_text(text, encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "out")
    out = parser.parse_args().out
    if (out / "manifest.json").exists():
        shutil.rmtree(out)  # only ever a folder this script made
    manifest = generate(out)
    print(f"Wrote {len(manifest['documents'])} documents to {out}")


if __name__ == "__main__":
    main()
