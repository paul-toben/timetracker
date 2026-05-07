"""Tests for PDF invoice generation."""

import tempfile
from datetime import date, time
from decimal import Decimal
from pathlib import Path

from timetracker.calculator import calculate_week
from timetracker.invoice import generate_invoice
from timetracker.models import PayeeInfo, Project, Reimbursement, TimeEntry


def _make_project() -> Project:
    return Project(
        id=1,
        name="Test Show",
        attention="Producer Name",
        address="123 Broadway",
        city_state_zip="New York, NY 10001",
        day_rate_minimum_hours=Decimal("10"),
        base_day_rate=Decimal("750"),
        ot_rate=Decimal("112.50"),
        seventh_day_rate=Decimal("1125"),
        seventh_day_hourly=Decimal("112.50"),
        per_diem=Decimal("75"),
        kit_fee=Decimal("250"),
    )


def _make_payee() -> PayeeInfo:
    return PayeeInfo(
        name="Paul Toben",
        address_line1="123 Main St",
        address_line2="Brooklyn, NY 11201",
        phone="555-1234",
        email="paul@example.com",
    )


def test_invoice_generates_pdf():
    """Invoice should generate a valid PDF file."""
    project = _make_project()
    payee = _make_payee()

    entries = [
        TimeEntry(
            project_id=1,
            date=date(2025, 10, 6),
            morning_call=time(9, 0),
            lunch=time(12, 0),
            afternoon_call=time(13, 0),
            dinner=time(18, 0),
            evening_call=time(19, 0),
            end_of_day=time(22, 0),
        )
    ]

    summary = calculate_week(entries, project, date(2025, 10, 6))

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "test_invoice.pdf"
        result = generate_invoice(payee, project, summary, out_path)
        assert result.exists()
        assert result.stat().st_size > 0
        # Check it starts with PDF magic bytes
        with open(result, "rb") as f:
            assert f.read(4) == b"%PDF"


def test_invoice_with_reimbursements():
    """Invoice with reimbursements should include them."""
    project = _make_project()
    payee = _make_payee()

    entries = [
        TimeEntry(
            project_id=1,
            date=date(2025, 10, 6),
            morning_call=time(9, 0),
            end_of_day=time(17, 0),
        )
    ]

    reimbursements = [
        Reimbursement(project_id=1, date=date(2025, 10, 6), description="Hotel", amount=Decimal("500")),
    ]

    summary = calculate_week(entries, project, date(2025, 10, 6), reimbursements)

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "test_invoice_reimb.pdf"
        result = generate_invoice(payee, project, summary, out_path)
        assert result.exists()
        assert summary.reimbursement_total == Decimal("500")
