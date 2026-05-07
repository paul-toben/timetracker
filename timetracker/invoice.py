"""PDF invoice generation using ReportLab."""

from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, KeepTogether,
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

from .models import PayeeInfo, Project, SimpleMonthSummary, WeekSummary

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _fmt_money(m: Decimal) -> str:
    if m == 0:
        return ""
    return f"${m:,.2f}"


def _fmt_hours(h: Decimal) -> str:
    if h == 0:
        return ""
    normalized = h.normalize()
    return f"{normalized:f}"


def generate_invoice(
    payee: PayeeInfo,
    project: Project,
    summary: WeekSummary,
    output_path: Path,
) -> Path:
    """Generate a PDF invoice and return the path."""
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=letter,
        leftMargin=0.5 * inch,
        rightMargin=0.5 * inch,
        topMargin=0.5 * inch,
        bottomMargin=0.5 * inch,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'InvoiceTitle', parent=styles['Heading1'], fontSize=16, spaceAfter=6
    )
    header_style = ParagraphStyle(
        'HeaderInfo', parent=styles['Normal'], fontSize=9, leading=12
    )
    small_style = ParagraphStyle(
        'Small', parent=styles['Normal'], fontSize=8, leading=10
    )

    elements = []

    # --- Header ---
    elements.append(Paragraph("INVOICE", title_style))
    elements.append(Spacer(1, 6))

    # Two-column header: Payee info (left) and Recipient info (right)
    header_data = [
        [
            Paragraph(
                f"<b>Payable To:</b><br/>"
                f"{payee.name}<br/>"
                f"{payee.address_line1}<br/>"
                f"{payee.address_line2}<br/>"
                f"{payee.phone}<br/>"
                f"{payee.email}",
                header_style,
            ),
            Paragraph(
                f"<b>Attention:</b> {project.attention}<br/>"
                f"<b>Project:</b> {project.name}<br/>"
                f"{project.address}<br/>"
                f"{project.city_state_zip}<br/><br/>"
                f"<b>Invoice Date:</b> {date.today().strftime('%B %d, %Y')}<br/>"
                f"<b>Week of:</b> {summary.week_start.strftime('%B %d, %Y')}",
                header_style,
            ),
        ]
    ]
    header_table = Table(header_data, colWidths=[3.5 * inch, 3.5 * inch])
    header_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
    ]))
    elements.append(header_table)
    elements.append(Spacer(1, 16))

    # --- Timesheet Grid ---
    elements.append(Paragraph("<b>Time Sheet</b>", styles['Heading3']))

    # Column headers: Label + Mon-Sun + Total
    col_headers = [""]
    for i, day_calc in enumerate(summary.days):
        d = summary.week_start + timedelta(days=i)
        label = f"{DAY_NAMES[i]}\n{d.month}/{d.day}"
        if day_calc.is_holiday:
            label += "\n[H]"
        if day_calc.is_seventh_day:
            label += "\n[7th]"
        if day_calc.entry and day_calc.entry.label:
            label += f"\n{day_calc.entry.label}"
        col_headers.append(label)
    col_headers.append("Total")

    grid_data = [col_headers]

    # Time entry rows
    def _get_time(d, field):
        if d.entry:
            t = getattr(d.entry, field, None)
            if t is None:
                return ""
            hour = t.hour
            minute = t.minute
            ampm = "A" if hour < 12 else "P"
            if hour == 0:
                hour = 12
            elif hour > 12:
                hour -= 12
            if minute:
                return f"{hour}:{minute:02d}{ampm}"
            return f"{hour}{ampm}"
        return ""

    time_fields = [
        ("Morning call", "morning_call"),
        ("Lunch", "lunch"),
        ("Afternoon call", "afternoon_call"),
        ("Dinner", "dinner"),
        ("Evening call", "evening_call"),
        ("End of day", "end_of_day"),
    ]
    for label, field in time_fields:
        grid_data.append(
            [label]
            + [_get_time(d, field) for d in summary.days]
            + [""]
        )

    # Blank separator row
    grid_data.append([""] * 9)

    # Session hours rows
    grid_data.append(
        ["Morning hrs"]
        + [_fmt_hours(d.morning_hours) for d in summary.days]
        + [_fmt_hours(sum(d.morning_hours for d in summary.days))]
    )
    grid_data.append(
        ["Afternoon hrs"]
        + [_fmt_hours(d.afternoon_hours) for d in summary.days]
        + [_fmt_hours(sum(d.afternoon_hours for d in summary.days))]
    )
    grid_data.append(
        ["Evening hrs"]
        + [_fmt_hours(d.evening_hours) for d in summary.days]
        + [_fmt_hours(sum(d.evening_hours for d in summary.days))]
    )
    grid_data.append(
        ["Total hrs"]
        + [_fmt_hours(d.total_hours) for d in summary.days]
        + [_fmt_hours(sum(d.total_hours for d in summary.days))]
    )
    grid_data.append(
        ["Straight hrs"]
        + [_fmt_hours(d.straight_hours) for d in summary.days]
        + [_fmt_hours(sum(d.straight_hours for d in summary.days))]
    )
    grid_data.append(
        ["OT hrs"]
        + [_fmt_hours(d.ot_hours) for d in summary.days]
        + [_fmt_hours(sum(d.ot_hours for d in summary.days))]
    )

    # Blank separator row
    grid_data.append([""] * 9)

    # Payment rows
    grid_data.append(
        ["Day rate"]
        + [_fmt_money(d.day_payment) for d in summary.days]
        + [_fmt_money(sum(d.day_payment for d in summary.days))]
    )
    grid_data.append(
        ["OT pay"]
        + [_fmt_money(d.ot_payment) for d in summary.days]
        + [_fmt_money(sum(d.ot_payment for d in summary.days))]
    )
    grid_data.append(
        ["Meal penalties"]
        + [str(d.meal_penalties) if d.meal_penalties else "" for d in summary.days]
        + [str(sum(d.meal_penalties for d in summary.days) or "")]
    )
    grid_data.append(
        ["Meal penalty $"]
        + [_fmt_money(d.meal_penalty_payment) for d in summary.days]
        + [_fmt_money(sum(d.meal_penalty_payment for d in summary.days))]
    )
    grid_data.append(
        ["Daily total"]
        + [_fmt_money(d.daily_total) for d in summary.days]
        + [_fmt_money(summary.payroll_subtotal)]
    )

    # Find the "Total hrs" row index for bold styling
    total_hrs_row = next(
        i for i, row in enumerate(grid_data) if row and row[0] == "Total hrs"
    )

    col_widths = [1.0 * inch] + [0.82 * inch] * 7 + [0.92 * inch]
    grid_table = Table(grid_data, colWidths=col_widths)
    grid_table.setStyle(TableStyle([
        # Header row
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4472C4')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTSIZE', (0, 0), (-1, -1), 7),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        ('FONTNAME', (0, 1), (0, -1), 'Helvetica-Bold'),
        # Grid
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F2F2F2')]),
        # Daily total row bold
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#D9E2F3')),
        # Total hrs row bold
        ('FONTNAME', (0, total_hrs_row), (-1, total_hrs_row), 'Helvetica-Bold'),
        # Totals column
        ('FONTNAME', (-1, 0), (-1, -1), 'Helvetica-Bold'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    elements.append(grid_table)
    elements.append(Spacer(1, 16))

    # --- Weekly Summary ---
    elements.append(Paragraph("<b>Weekly Summary</b>", styles['Heading3']))

    summary_data = [
        ["Payroll subtotal", f"${summary.payroll_subtotal:,.2f}"],
        [
            f"Per diem ({summary.days_in_residence} days × ${project.per_diem})",
            f"${summary.per_diem_total:,.2f}",
        ],
        ["Kit fee", f"${summary.kit_fee:,.2f}"],
    ]

    if summary.reimbursements:
        summary_data.append(["", ""])
        summary_data.append(["Reimbursements", ""])
        for r in summary.reimbursements:
            summary_data.append([f"  {r.description}", f"${r.amount:,.2f}"])
        summary_data.append(["Reimbursements total", f"${summary.reimbursement_total:,.2f}"])

    summary_data.append(["", ""])
    summary_data.append(["GRAND TOTAL", f"${summary.grand_total:,.2f}"])

    summary_table = Table(summary_data, colWidths=[4.5 * inch, 2.0 * inch])
    summary_table.setStyle(TableStyle([
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('LINEABOVE', (0, -1), (-1, -1), 1, colors.black),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    elements.append(summary_table)

    doc.build(elements)
    return output_path


def generate_simple_invoice(
    payee: PayeeInfo,
    project: Project,
    summary: SimpleMonthSummary,
    output_path: Path,
) -> Path:
    """Generate a simple monthly PDF invoice."""
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=letter,
        leftMargin=0.5 * inch,
        rightMargin=0.5 * inch,
        topMargin=0.5 * inch,
        bottomMargin=0.5 * inch,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'SimpleInvoiceTitle', parent=styles['Heading1'], fontSize=16, spaceAfter=6
    )
    header_style = ParagraphStyle(
        'SimpleHeaderInfo', parent=styles['Normal'], fontSize=9, leading=12
    )

    elements = []

    # --- Header ---
    elements.append(Paragraph("Invoice", title_style))
    elements.append(Spacer(1, 12))

    # Header block matching the PDF: Attention, Company Name, Address, etc.
    month_label = summary.month_start.strftime("%B %Y")
    header_data = [
        ["Attention:", project.attention, "Project:", project.name],
        ["Company Name:", project.company_name, "", ""],
        ["Address:", project.address, "", ""],
        ["City, State Zip Code:", project.city_state_zip, "", ""],
        ["Invoice Date:", date.today().isoformat(), "", ""],
    ]
    header_table = Table(
        header_data,
        colWidths=[1.5 * inch, 2.5 * inch, 0.8 * inch, 2.5 * inch],
    )
    header_table.setStyle(TableStyle([
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, 0), 'Helvetica-Bold'),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#D9E2F3')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#4472C4')),
    ]))
    elements.append(header_table)
    elements.append(Spacer(1, 24))

    # --- Line items table ---
    grid_data = [["Date", "Description", "Cost"]]

    for entry in summary.entries:
        grid_data.append([
            entry.date.isoformat(),
            entry.label,
            _fmt_money(entry.cost),
        ])

    for r in summary.reimbursements:
        grid_data.append([
            "",
            r.description,
            _fmt_money(r.amount),
        ])

    # Total row
    grid_data.append(["", "", ""])  # blank separator
    grid_data.append(["Total:", "", f"${summary.grand_total:,.2f}"])

    col_widths = [1.2 * inch, 3.8 * inch, 1.5 * inch]
    grid_table = Table(grid_data, colWidths=col_widths)

    style_commands = [
        # Header row
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4472C4')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('ALIGN', (2, 0), (2, -1), 'RIGHT'),
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        # Grid lines on data rows (not blank/total)
        ('LINEBELOW', (0, 0), (-1, -3), 0.5, colors.HexColor('#D9E2F3')),
        # Total row
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('FONTNAME', (0, -1), (0, -1), 'Helvetica-Bold'),
        ('TEXTCOLOR', (0, -1), (0, -1), colors.HexColor('#4472C4')),
        ('LINEABOVE', (0, -1), (-1, -1), 1, colors.HexColor('#4472C4')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
    ]
    # Alternating row backgrounds for data rows
    for i in range(1, len(grid_data) - 2):
        if i % 2 == 0:
            style_commands.append(
                ('BACKGROUND', (0, i), (-1, i), colors.HexColor('#F2F2F2'))
            )
    grid_table.setStyle(TableStyle(style_commands))
    elements.append(grid_table)
    elements.append(Spacer(1, 24))

    # --- Payee info ---
    payee_data = [
        ["Payable To:", payee.name],
        ["", payee.address_line1],
        ["", payee.address_line2],
        ["", payee.phone],
        ["", payee.email],
    ]
    payee_table = Table(payee_data, colWidths=[1.5 * inch, 4.0 * inch])
    payee_table.setStyle(TableStyle([
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ('LINEBELOW', (0, 0), (-1, -1), 0.5, colors.HexColor('#D9E2F3')),
    ]))
    elements.append(payee_table)
    elements.append(Spacer(1, 36))

    # --- Sign-off ---
    elements.append(Paragraph("Sincerely,", styles['Normal']))
    elements.append(Spacer(1, 12))
    elements.append(Paragraph(payee.name, styles['Normal']))

    doc.build(elements)
    return output_path
