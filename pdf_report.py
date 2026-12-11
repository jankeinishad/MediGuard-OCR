"""
pdf_report.py
--------------
Generates the "Patient Medication Report" as a real, structured PDF
document (reportlab/Platypus) - not a screenshot of the webpage.

This module only *renders* data that's handed to it. It doesn't query the
database, doesn't touch OCR/interaction-checking, and doesn't compute
anything the rest of the app doesn't already compute (severities, active/
expiring/expired status, clinical recommendations, etc. all come from the
existing models and interaction_checker.get_clinical_recommendation() -
see app.py's _gather_report_data(), which is the single source of truth
this module and the on-screen reports.html page both read from).
"""
import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether,
)

PAGE_SIZE = A4
MARGIN = 18 * mm

BRAND_TEAL = colors.HexColor("#0F766E")
BRAND_TEAL_DARK = colors.HexColor("#0B4F49")
INK = colors.HexColor("#1F2937")
INK_SOFT = colors.HexColor("#6B7280")
LINE = colors.HexColor("#E2E8F0")
PAPER_SUNKEN = colors.HexColor("#F1F5F4")

SEVERITY_COLORS = {
    "severe": (colors.HexColor("#FEE2E2"), colors.HexColor("#B91C1C")),
    "moderate": (colors.HexColor("#FFEDD5"), colors.HexColor("#C2410C")),
    "mild": (colors.HexColor("#FEF9C3"), colors.HexColor("#A16207")),
    "none": (colors.HexColor("#DCFCE7"), colors.HexColor("#15803D")),
}
STATUS_COLORS = {
    "active": (colors.HexColor("#DCFCE7"), colors.HexColor("#15803D")),
    "expiring_soon": (colors.HexColor("#FEF9C3"), colors.HexColor("#A16207")),
    "expired": (colors.HexColor("#FEE2E2"), colors.HexColor("#B91C1C")),
}
STATUS_LABELS = {"active": "Active", "expiring_soon": "Expiring Soon", "expired": "Expired"}

DISCLAIMER_TEXT = (
    "MediGuard provides informational assistance based on prescription and medication data. "
    "It does not replace professional medical advice, diagnosis, or treatment."
)


def _styles():
    ss = getSampleStyleSheet()
    ss.add(ParagraphStyle("MGBrand", parent=ss["Title"], fontName="Helvetica-Bold",
                           fontSize=20, textColor=BRAND_TEAL, leading=24, spaceAfter=0))
    ss.add(ParagraphStyle("MGTagline", parent=ss["Normal"], fontName="Helvetica",
                           fontSize=8.5, textColor=INK_SOFT, spaceAfter=0))
    ss.add(ParagraphStyle("MGReportTitle", parent=ss["Normal"], fontName="Helvetica-Bold",
                           fontSize=13, textColor=INK, spaceBefore=6, spaceAfter=0))
    ss.add(ParagraphStyle("MGSectionHead", parent=ss["Heading2"], fontName="Helvetica-Bold",
                           fontSize=12.5, textColor=BRAND_TEAL_DARK, spaceBefore=16, spaceAfter=6,
                           borderWidth=0, borderPadding=0))
    ss.add(ParagraphStyle("MGBody", parent=ss["Normal"], fontName="Helvetica",
                           fontSize=9.3, textColor=INK, leading=13))
    ss.add(ParagraphStyle("MGBodySoft", parent=ss["Normal"], fontName="Helvetica",
                           fontSize=8.6, textColor=INK_SOFT, leading=12))
    ss.add(ParagraphStyle("MGCell", parent=ss["Normal"], fontName="Helvetica",
                           fontSize=8.6, textColor=INK, leading=11.5))
    ss.add(ParagraphStyle("MGCellBold", parent=ss["Normal"], fontName="Helvetica-Bold",
                           fontSize=8.6, textColor=INK, leading=11.5))
    ss.add(ParagraphStyle("MGCellHead", parent=ss["Normal"], fontName="Helvetica-Bold",
                           fontSize=8.3, textColor=colors.white, leading=11))
    ss.add(ParagraphStyle("MGSeverityBadge", parent=ss["Normal"], fontName="Helvetica-Bold",
                           fontSize=7.6, leading=9.5))
    ss.add(ParagraphStyle("MGDisclaimer", parent=ss["Normal"], fontName="Helvetica-Oblique",
                           fontSize=8, textColor=INK_SOFT, leading=11.5))
    ss.add(ParagraphStyle("MGEmpty", parent=ss["Normal"], fontName="Helvetica-Oblique",
                           fontSize=9, textColor=INK_SOFT, leading=12))
    return ss


class _NumberedCanvas(pdfcanvas.Canvas):
    """
    Standard reportlab pattern for "Page X of Y": Platypus builds pages one
    at a time and doesn't know the final page count until the whole
    document is done, so each page's canvas state is buffered and only
    drawn once the total is known, then every page is stamped in a second
    pass. This is what gives real, accurate page numbers instead of
    something that has to guess/hardcode a page count.
    """
    def __init__(self, *args, **kwargs):
        pdfcanvas.Canvas.__init__(self, *args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_footer(total_pages)
            pdfcanvas.Canvas.showPage(self)
        pdfcanvas.Canvas.save(self)

    def _draw_footer(self, total_pages):
        self.saveState()
        self.setStrokeColor(LINE)
        self.setLineWidth(0.5)
        y = MARGIN - 6
        self.line(MARGIN, y + 10, PAGE_SIZE[0] - MARGIN, y + 10)
        self.setFont("Helvetica", 7.5)
        self.setFillColor(INK_SOFT)
        self.drawString(MARGIN, y, "MediGuard \u2014 Patient Medication Report")
        page_num = self._pageNumber
        self.drawCentredString(PAGE_SIZE[0] / 2.0, y, f"Page {page_num} of {total_pages}")
        self.drawRightString(PAGE_SIZE[0] - MARGIN, y,
                              f"Generated {datetime.now().strftime('%d %b %Y, %H:%M')}")
        self.restoreState()


def _header_flowable(patient, generated_at, styles):
    """The report's title block - part of the flowing story (not the page
    footer), so it only appears once at the very top of page 1."""
    brand = Table(
        [[Paragraph("MediGuard", styles["MGBrand"]),
          Paragraph(f"Report Date<br/>{generated_at.strftime('%d %b %Y')}", styles["MGBodySoft"])]],
        colWidths=[None, 45 * mm],
    )
    brand.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    tagline = Paragraph("AI-Assisted Prescription &amp; Medication Management System", styles["MGTagline"])
    title = Paragraph(f"Patient Medication Report \u2014 {patient.name}", styles["MGReportTitle"])
    rule = Table([[""]], colWidths=[None], rowHeights=[2])
    rule.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 1.4, BRAND_TEAL)]))
    return [brand, Spacer(1, 2), tagline, title, Spacer(1, 6), rule, Spacer(1, 12)]


def _info_table(rows, styles, label_width=42 * mm):
    """Two-column label/value info card, used for Patient Info + Prescription Summary."""
    data = [[Paragraph(f"<b>{label}</b>", styles["MGCellBold"]), Paragraph(str(value), styles["MGCell"])]
            for label, value in rows]
    t = Table(data, colWidths=[label_width, None])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PAPER_SUNKEN),
        ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return t


def _section_head(text, styles):
    return Paragraph(text, styles["MGSectionHead"])


def _medications_table(meds, styles):
    """Section 3 - Medicine Name | Dosage | Frequency | Duration | Status.
    Long names wrap because every cell is a Paragraph, not a raw string;
    repeatRows=1 reprints the header row automatically if the table splits
    across a page boundary, and Platypus splits row-by-row (never mid-row),
    so a row is never cut in half across pages."""
    header = [Paragraph(h, styles["MGCellHead"]) for h in
              ["Medicine Name", "Dosage", "Frequency", "Duration", "Status"]]
    data = [header]
    row_status = []
    for m in meds:
        status = m.status()
        row_status.append(status)
        data.append([
            Paragraph(m.drug_name or "\u2014", styles["MGCellBold"]),
            Paragraph(m.dosage or "\u2014", styles["MGCell"]),
            Paragraph(m.frequency or "\u2014", styles["MGCell"]),
            Paragraph(f"{m.duration_days} days" if m.duration_days else "\u2014", styles["MGCell"]),
            Paragraph(STATUS_LABELS.get(status, status.title()), styles["MGCell"]),
        ])
    t = Table(data, colWidths=[46 * mm, 24 * mm, 32 * mm, 22 * mm, None], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), BRAND_TEAL),
        ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PAPER_SUNKEN]),
    ]
    for i, status in enumerate(row_status, start=1):
        bg, fg = STATUS_COLORS.get(status, (colors.white, INK))
        style.append(("TEXTCOLOR", (4, i), (4, i), fg))
    t.setStyle(TableStyle(style))
    return t


def _status_summary(active_meds, styles):
    """Section 4 - Active / Expiring Soon / Expired counts as professional
    status chips, driven by the same Medication.status() the rest of the
    app already uses (models.py) - not a separate/new calculation."""
    counts = {"active": 0, "expiring_soon": 0, "expired": 0}
    for m in active_meds:
        counts[m.status()] = counts.get(m.status(), 0) + 1

    def chip(label, count, bg, fg):
        p = Paragraph(f"<b>{count}</b><br/>{label}", ParagraphStyle(
            "chip", fontName="Helvetica", fontSize=9, textColor=fg, alignment=TA_CENTER, leading=13))
        c = Table([[p]], colWidths=[55 * mm], rowHeights=[16 * mm])
        c.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), bg),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ]))
        return c

    active_bg, active_fg = STATUS_COLORS["active"]
    soon_bg, soon_fg = STATUS_COLORS["expiring_soon"]
    exp_bg, exp_fg = STATUS_COLORS["expired"]
    row = Table([[
        chip("Active Medications", counts["active"], active_bg, active_fg),
        chip("Expiring Soon", counts["expiring_soon"], soon_bg, soon_fg),
        chip("Expired Medications", counts["expired"], exp_bg, exp_fg),
    ]], colWidths=[None, None, None])
    row.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    note = Paragraph(
        "Expired medications remain on record for medical history - they are never deleted.",
        styles["MGBodySoft"])
    return [row, Spacer(1, 4), note]


def _interactions_section(alerts, get_clinical_recommendation, styles):
    """Section 5 - Drug A | Drug B | Severity | Reason | Recommendation.
    Every cell is a Paragraph so long descriptions/recommendations wrap
    instead of overflowing their column or the page."""
    if not alerts:
        return [Paragraph(
            "\u2713 SAFE \u2014 No drug interaction alerts are on record for this patient's "
            "current medication history.", styles["MGBody"])]

    header = [Paragraph(h, styles["MGCellHead"]) for h in
              ["Drug A", "Drug B", "Severity", "Reason", "Recommendation"]]
    data = [header]
    row_sev = []
    for a in alerts:
        sev = (a.severity or "none").lower()
        row_sev.append(sev)
        data.append([
            Paragraph(a.new_drug or "\u2014", styles["MGCellBold"]),
            Paragraph(a.conflicting_drug or "\u2014", styles["MGCellBold"]),
            Paragraph(sev.upper(), styles["MGSeverityBadge"]),
            Paragraph(a.description or "No description available.", styles["MGCell"]),
            Paragraph(get_clinical_recommendation(sev), styles["MGCell"]),
        ])
    t = Table(data, colWidths=[21 * mm, 21 * mm, 23 * mm, 46 * mm, None], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), BRAND_TEAL),
        ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PAPER_SUNKEN]),
    ]
    for i, sev in enumerate(row_sev, start=1):
        bg, fg = SEVERITY_COLORS.get(sev, SEVERITY_COLORS["mild"])
        style.append(("BACKGROUND", (2, i), (2, i), bg))
        style.append(("TEXTCOLOR", (2, i), (2, i), fg))
    t.setStyle(TableStyle(style))
    return [t]


def build_patient_pdf(patient, active_meds, expired_meds, all_meds, alerts, visit_list,
                       get_clinical_recommendation, generated_at=None):
    """
    Builds the full report and returns raw PDF bytes.
    All inputs are the SAME already-computed objects app.py's
    _gather_report_data() hands to the on-screen reports.html page - this
    function only lays them out, it doesn't invent or recompute anything.
    """
    generated_at = generated_at or datetime.now()
    styles = _styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=PAGE_SIZE,
        leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN, bottomMargin=MARGIN + 6 * mm,
        title=f"MediGuard Medication Report - {patient.name}",
        author="MediGuard",
    )

    story = []
    story += _header_flowable(patient, generated_at, styles)

    # ---- Section 1: Patient Information ----
    story.append(_section_head("1. Patient Information", styles))
    story.append(_info_table([
        ("Patient Name", patient.name),
        ("Patient ID", f"MRN-{patient.id:05d}"),
        ("Age", f"{patient.age} years" if patient.age else "Not recorded"),
        ("Registration Date", patient.created_at.strftime("%d %b %Y") if patient.created_at else "\u2014"),
    ], styles))
    story.append(Spacer(1, 4))

    # ---- Section 2: Prescription Summary ----
    story.append(_section_head("2. Prescription Summary", styles))
    if visit_list:
        latest = visit_list[0]
        scanned_count = sum(1 for m in all_meds if m.source_image)
        story.append(_info_table([
            ("Most Recent Prescription", latest["date"].strftime("%d %b %Y") if latest["date"] else "\u2014"),
            ("Prescribing Doctor", latest["doctor"] or "Not recorded"),
            ("Total Medicines on Record", str(len(all_meds))),
            ("Source / Scan Information",
             f"{scanned_count} of {len(all_meds)} medicine{'s' if len(all_meds) != 1 else ''} "
             f"added via OCR-scanned prescription" if scanned_count else "Entered without a scanned image"),
        ], styles))
    else:
        story.append(Paragraph("No prescriptions have been recorded for this patient yet.", styles["MGEmpty"]))
    story.append(Spacer(1, 4))

    # ---- Section 3: Medications ----
    story.append(_section_head("3. Medications", styles))
    if all_meds:
        story.append(_medications_table(all_meds, styles))
    else:
        story.append(Paragraph("No medications have been recorded for this patient yet.", styles["MGEmpty"]))
    story.append(Spacer(1, 4))

    # ---- Section 4: Medication Status ----
    story.append(_section_head("4. Medication Status", styles))
    if active_meds:
        story += _status_summary(active_meds, styles)
    else:
        story.append(Paragraph("No active medications at this time.", styles["MGEmpty"]))
    story.append(Spacer(1, 4))

    # ---- Section 5: Drug Interaction Alerts ----
    story.append(_section_head("5. Drug Interaction Alerts", styles))
    story += _interactions_section(alerts, get_clinical_recommendation, styles)
    story.append(Spacer(1, 4))

    # ---- Section 6: Medication Summary ----
    story.append(_section_head("6. Medication Summary", styles))
    if all_meds:
        names = ", ".join(sorted({m.drug_name for m in all_meds}))
        summary_text = (
            f"This patient's record includes {len(all_meds)} medicine entr"
            f"{'y' if len(all_meds) == 1 else 'ies'} across {len(visit_list)} recorded "
            f"visit{'s' if len(visit_list) != 1 else ''}: {names}. "
            f"{len(active_meds)} currently active, {len(expired_meds)} expired. "
            f"{len(alerts)} interaction alert{'s' if len(alerts) != 1 else ''} logged to date."
        )
        story.append(Paragraph(summary_text, styles["MGBody"]))
    else:
        story.append(Paragraph("No medication history to summarize yet.", styles["MGEmpty"]))
    story.append(Spacer(1, 10))

    # ---- Section 7: Disclaimer ----
    disclaimer = Table([[Paragraph(DISCLAIMER_TEXT, styles["MGDisclaimer"])]], colWidths=[None])
    disclaimer.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PAPER_SUNKEN),
        ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(KeepTogether(disclaimer))

    doc.build(story, canvasmaker=_NumberedCanvas)
    return buf.getvalue()
