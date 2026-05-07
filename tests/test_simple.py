"""Tests for simple project features: parser, calculator, and invoice."""

from datetime import date
from decimal import Decimal
from pathlib import Path

from timetracker.parser import parse_simple_entry
from timetracker.calculator import calculate_simple_month, get_month_start
from timetracker.models import PayeeInfo, Project, Reimbursement, SimpleEntry, SimpleMonthSummary
from timetracker.invoice import generate_simple_invoice


# --- Parser ---

def test_parse_simple_hours_with_label():
    result = parse_simple_entry("8 hours :: Onsite")
    assert result.hours == Decimal("8")
    assert result.label == "Onsite"


def test_parse_simple_decimal_hours():
    result = parse_simple_entry("4.5 hours :: Drafting")
    assert result.hours == Decimal("4.5")
    assert result.label == "Drafting"


def test_parse_simple_hrs_abbreviation():
    result = parse_simple_entry("2 hrs :: Meeting")
    assert result.hours == Decimal("2")
    assert result.label == "Meeting"


def test_parse_simple_hour_singular():
    result = parse_simple_entry("1 hour :: Quick call")
    assert result.hours == Decimal("1")
    assert result.label == "Quick call"


def test_parse_simple_no_label():
    result = parse_simple_entry("8 hours")
    assert result.hours == Decimal("8")
    assert result.label == ""


def test_parse_simple_quarter_hour():
    result = parse_simple_entry("0.25 hrs :: Phone call")
    assert result.hours == Decimal("0.25")
    assert result.label == "Phone call"


# --- Date prefix parsing ---

def test_parse_simple_month_day_prefix():
    ref = date(2026, 3, 10)
    result = parse_simple_entry("march 3 1 hour :: Onboarding", ref)
    assert result.hours == Decimal("1")
    assert result.label == "Onboarding"
    assert result.entry_date == date(2026, 3, 3)


def test_parse_simple_on_month_day():
    ref = date(2026, 3, 10)
    result = parse_simple_entry("on March 3, 1 hour :: Onboarding", ref)
    assert result.hours == Decimal("1")
    assert result.entry_date == date(2026, 3, 3)


def test_parse_simple_day_of_week():
    ref = date(2026, 3, 4)  # Wednesday
    result = parse_simple_entry("mon 8 hours :: Onsite", ref)
    assert result.hours == Decimal("8")
    assert result.label == "Onsite"
    assert result.entry_date == date(2026, 3, 2)  # Monday of that week


def test_parse_simple_iso_date_prefix():
    ref = date(2026, 3, 10)
    result = parse_simple_entry("2026-03-03 4.5 hours :: Drafting", ref)
    assert result.hours == Decimal("4.5")
    assert result.entry_date == date(2026, 3, 3)


def test_parse_simple_no_date():
    result = parse_simple_entry("8 hours :: Onsite")
    assert result.hours == Decimal("8")
    assert result.entry_date is None


def test_parse_simple_on_day_name():
    ref = date(2026, 3, 4)  # Wednesday
    result = parse_simple_entry("on friday 2 hours :: Meeting", ref)
    assert result.hours == Decimal("2")
    assert result.entry_date == date(2026, 3, 6)


# --- Delete/clear ---

def test_parse_simple_date_clear():
    ref = date(2026, 3, 10)
    result = parse_simple_entry("march 3 clear", ref)
    assert result.is_delete is True
    assert result.entry_date == date(2026, 3, 3)
    assert result.label == ""


def test_parse_simple_date_delete():
    ref = date(2026, 3, 10)
    result = parse_simple_entry("march 3 delete", ref)
    assert result.is_delete is True
    assert result.entry_date == date(2026, 3, 3)


def test_parse_simple_date_delete_with_label():
    ref = date(2026, 3, 10)
    result = parse_simple_entry("march 3 delete :: Onboarding", ref)
    assert result.is_delete is True
    assert result.entry_date == date(2026, 3, 3)
    assert result.label == "Onboarding"


def test_parse_simple_day_clear():
    ref = date(2026, 3, 4)  # Wednesday
    result = parse_simple_entry("mon clear", ref)
    assert result.is_delete is True
    assert result.entry_date == date(2026, 3, 2)


# --- Calculator ---

def test_calculate_simple_month_basic():
    entries = [
        SimpleEntry(date=date(2026, 3, 2), hours=Decimal("8"), label="Onsite", cost=Decimal("400")),
        SimpleEntry(date=date(2026, 3, 3), hours=Decimal("10"), label="Onsite", cost=Decimal("500")),
    ]
    summary = calculate_simple_month(entries, date(2026, 3, 1))
    assert summary.entries_total == Decimal("900")
    assert summary.grand_total == Decimal("900")


def test_calculate_simple_month_with_reimbursements():
    entries = [
        SimpleEntry(date=date(2026, 3, 2), hours=Decimal("8"), label="Onsite", cost=Decimal("400")),
    ]
    reimbursements = [
        Reimbursement(date=date(2026, 3, 5), description="Flight", amount=Decimal("500")),
    ]
    summary = calculate_simple_month(entries, date(2026, 3, 1), reimbursements)
    assert summary.entries_total == Decimal("400")
    assert summary.reimbursement_total == Decimal("500")
    assert summary.grand_total == Decimal("900")


def test_calculate_simple_month_empty():
    summary = calculate_simple_month([], date(2026, 3, 1))
    assert summary.entries_total == Decimal("0")
    assert summary.grand_total == Decimal("0")


def test_get_month_start():
    assert get_month_start(date(2026, 3, 15)) == date(2026, 3, 1)
    assert get_month_start(date(2026, 1, 31)) == date(2026, 1, 1)


# --- Invoice ---

def test_simple_invoice_generates_pdf(tmp_path):
    payee = PayeeInfo(
        name="Test User", address_line1="123 Main St",
        address_line2="City, ST 12345", phone="555-1234", email="test@test.com",
    )
    project = Project(
        name="Test Project", project_type="simple",
        attention="Client Name", company_name="Client Co",
        address="456 Elm St", city_state_zip="Town, ST 67890",
        hourly_rate=Decimal("50"),
    )
    entries = [
        SimpleEntry(date=date(2026, 3, 2), hours=Decimal("8"), label="Onsite", cost=Decimal("400")),
        SimpleEntry(date=date(2026, 3, 3), hours=Decimal("4"), label="Drafting", cost=Decimal("200")),
    ]
    reimbursements = [
        Reimbursement(date=date(2026, 3, 5), description="Supplies", amount=Decimal("75.50")),
    ]
    summary = calculate_simple_month(entries, date(2026, 3, 1), reimbursements)

    out_path = tmp_path / "test_invoice.pdf"
    result = generate_simple_invoice(payee, project, summary, out_path)
    assert result.exists()
    assert result.stat().st_size > 0
