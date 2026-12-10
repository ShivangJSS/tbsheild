"""PDF documents made on the server (ReportLab, BSD licence): lab report and e-prescription.
Branding guideline: U.S. flag far left, REACH in the middle, JSI far right, one line; disclaimer on every document."""
import io
import json
from pathlib import Path

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

LOGOS = Path(__file__).resolve().parents[1] / "assets" / "logos"
DISCLAIMER = ("This product is made possible by the generous support of the United States Government. The contents are the responsibility of REACH and do not necessarily "
              "reflect the views of the United States Government. The Tuberculosis Implementation Agreement Framework project is a global cooperative agreement (No:7200AA19CA00013) led by JSI.")
INK = colors.HexColor("#102D68")
_base = getSampleStyleSheet()["Normal"]
P = ParagraphStyle("p", parent=_base, fontSize=10, leading=14)
SMALL = ParagraphStyle("small", parent=_base, fontSize=7.5, leading=10, textColor=colors.HexColor("#64748B"))
H = ParagraphStyle("h", parent=_base, fontSize=15, leading=19, textColor=colors.white, fontName="Helvetica-Bold")
LABEL = ParagraphStyle("label", parent=_base, fontSize=8, leading=11, textColor=INK, fontName="Helvetica-Bold")


def _latin(s) -> str:
    """The built-in PDF font covers Latin-1; a few symbols are written in plain text."""
    s = "" if s is None else str(s)
    for a, b in (("–", "-"), ("—", "-"), ("≥", ">= "), ("≤", "<= "), ("→", "to"), ("’", "'"), ("&", "&amp;"), ("<", "&lt;"), (">", "&gt;")):
        s = s.replace(a, b)
    return s.encode("latin-1", "ignore").decode("latin-1")


def _logo(name: str, height: float):
    path = LOGOS / name
    if not path.exists():
        return ""
    img = Image(str(path)); ratio = img.imageWidth / img.imageHeight
    img.drawHeight, img.drawWidth = height, height * ratio
    return img


def _build(title: str, ref: str, sections: list, footer_note: str) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm, title=_latin(title), author="TB Shield")
    width = A4[0] - 28 * mm
    head = Table([[_logo("us-flag.png", 15 * mm), _logo("reach.png", 9.5 * mm), _logo("jsi.png", 15 * mm)]], colWidths=[width / 3] * 3)
    head.setStyle(TableStyle([("ALIGN", (0, 0), (0, 0), "LEFT"), ("ALIGN", (1, 0), (1, 0), "CENTER"), ("ALIGN", (2, 0), (2, 0), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    bar = Table([[Paragraph(_latin(title), H), Paragraph(_latin(ref), ParagraphStyle("r", parent=P, textColor=colors.white, alignment=2))]], colWidths=[width * 0.7, width * 0.3])
    bar.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), INK), ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    story = [head, Spacer(1, 5 * mm), bar]
    for heading, rows in sections:
        story += [Spacer(1, 4 * mm), Paragraph(_latin(heading).upper(), LABEL), Spacer(1, 1 * mm)]
        if rows and hasattr(rows[0], "wrapOn"):                  # ready-made pieces, e.g. the lab's images
            story += rows
        elif rows and isinstance(rows[0], (list, tuple)) and len(rows[0]) == 2:
            t = Table([[Paragraph(_latin(k), ParagraphStyle("k", parent=P, textColor=colors.HexColor("#64748B"))), Paragraph("<b>" + _latin(v) + "</b>", P)] for k, v in rows], colWidths=[45 * mm, width - 45 * mm])
            t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
            story.append(t)
        elif rows and isinstance(rows[0], (list, tuple)):
            cols = len(rows[0])
            t = Table([[Paragraph(("<b>%s</b>" if i == 0 else "%s") % _latin(c), P) for c in r] for i, r in enumerate(rows)], colWidths=[width / cols] * cols, repeatRows=1)
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF2F9")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(t)
        else:
            story += [Paragraph(_latin(line), P) for line in rows]
    story += [Spacer(1, 8 * mm), Paragraph(_latin(footer_note), SMALL), Spacer(1, 1.5 * mm), Paragraph(_latin(DISCLAIMER), SMALL)]
    doc.build(story)
    return buf.getvalue()


def _photo(path, max_w: float, max_h: float):
    """An uploaded image scaled to fit the page, or None when the file is missing or is not a readable image.
    The picture is decoded fully here (Pillow), so a damaged upload is left out instead of breaking the whole PDF."""
    try:
        with PILImage.open(path) as pic:
            pic.load()
            pic = pic.convert("RGB")
            pic.thumbnail((1600, 1600))                 # keeps the PDF small; still sharp when printed
            buf = io.BytesIO(); pic.save(buf, "JPEG", quality=85); buf.seek(0)
            w, h = pic.size
    except Exception:
        return None
    k = min(max_w / w, max_h / h)
    return Image(buf, width=w * k, height=h * k)


def lab_report(*, voucher_id, ben, facility, doctor, test, lab, result, corrections, images=()) -> bytes:
    sections = [
        ("Beneficiary", [("Name", ben.name), ("Beneficiary ID", ben.beneficiary_id), ("Age / Gender", f"{ben.age} / {ben.gender}"), ("Referred by", f"{doctor or 'Doctor'}, {facility.name}")]),
        ("Test", [("Test", test.name), ("Lab", lab.name), ("Test done on", f"{result['test_done_on']:%d %b %Y}"), ("Reported on", f"{result['reported_on']:%d %b %Y}" if result["reported_on"] else "Report pending")]),
        ("Result", [("Result", result["label"] or "Report pending")] + ([("Reading", f"{result['reading_mm']} mm")] if result["reading_mm"] is not None else []) + ([("Remarks", result["remarks"])] if result["remarks"] else [])),
    ]
    if corrections:
        sections.append(("Corrected report", ["This report replaces the earlier one."] + [f"{c['from']} to {c['to']} - {c['reason']} ({c['at']:%d %b %Y})" for c in corrections]))
    # 25 Nov 2026: the X-ray / reading photo uploaded by the lab is part of the report
    width = A4[0] - 28 * mm
    pictures, skipped = [], 0
    for kind, path in images:
        pic = _photo(path, width, 120 * mm)
        if pic is None: skipped += 1; continue
        pictures += [pic, Paragraph(_latin(kind), SMALL), Spacer(1, 3 * mm)]
    if skipped: pictures.append(Paragraph(_latin(f"{skipped} uploaded file{'s' if skipped > 1 else ''} could not be shown here; open {'them' if skipped > 1 else 'it'} in the TB Shield MIS."), SMALL))
    if pictures: sections.append(("Images uploaded by the lab", pictures))
    sections.append(("Advice", [f"Please show this report to your doctor at {facility.name}. Do not start or stop any medicine on your own."]))
    return _build(f"{test.name} report", voucher_id, sections, "Generated by TB Shield.")


def prescription(*, rx, ben, facility, doctor, regimen, consult) -> bytes:
    meds = json.loads(rx.medicines_json or "[]")
    advice = json.loads(rx.advice_json or "[]")
    sections = [
        ("Patient", [("Name", ben.name), ("Beneficiary ID", ben.beneficiary_id), ("Age / Gender", f"{ben.age} / {ben.gender}")] + ([("Weight", f"{rx.weight_kg} kg")] if rx.weight_kg else [])),
        ("Consultation", [("Doctor", doctor.name + (f" ({doctor.specialty})" if doctor.specialty else "")), ("Facility", facility.name), ("Date", f"{(rx.signed_at or consult.scheduled_at):%d %b %Y}" if (rx.signed_at or consult.scheduled_at) else ""),
                          ("Reason", consult.reason)] + ([("Regimen", regimen.name)] if regimen else [])),
        ("Medicines", [["Medicine", "Dose", "Frequency", "Duration"]] + [list(row)[:4] + [""] * (4 - len(row)) for row in meds] if meds else ["No medicines prescribed."]),
    ]
    if advice: sections.append(("Advice", [f"- {a}" for a in advice]))
    if rx.note: sections.append(("Note", [rx.note]))
    signed = f"Signed electronically by {doctor.name}" + (f", Reg. No. {doctor.registration_no}" if doctor.registration_no else "") + (f" on {rx.signed_at:%d %b %Y, %H:%M} UTC" if rx.signed_at else "")
    sections.append(("Signature", [signed]))
    return _build("e-Prescription", rx.rx_no, sections, "Issued after a video consultation through TB Shield.")
