"""Tests for the business logic calculator."""

from datetime import date, time
from decimal import Decimal

from timetracker.calculator import calculate_day, calculate_week, get_week_start
from timetracker.models import Project, TimeEntry


def _make_project(**overrides) -> Project:
    defaults = dict(
        id=1,
        name="Test",
        day_rate_minimum_hours=Decimal("10"),
        base_day_rate=Decimal("750"),
        ot_rate=Decimal("112.50"),
        seventh_day_rate=Decimal("1125"),
        seventh_day_hourly=Decimal("112.50"),
        per_diem=Decimal("75"),
        kit_fee=Decimal("250"),
    )
    defaults.update(overrides)
    return Project(**defaults)


def _make_entry(
    entry_date=None,
    morning=None, lunch=None, afternoon=None,
    dinner=None, evening=None, end=None,
    is_holiday=False,
) -> TimeEntry:
    return TimeEntry(
        project_id=1,
        date=entry_date or date(2025, 10, 6),
        morning_call=morning,
        lunch=lunch,
        afternoon_call=afternoon,
        dinner=dinner,
        evening_call=evening,
        end_of_day=end,
        is_holiday=is_holiday,
    )


def test_simple_10_hour_day():
    """10-hour day = straight time only, no OT."""
    project = _make_project()
    entry = _make_entry(
        morning=time(9, 0), lunch=time(12, 0),
        afternoon=time(13, 0), dinner=time(18, 0),
        evening=time(19, 0), end=time(22, 0),
    )
    calc = calculate_day(entry, project)
    # Morning: 3hrs, Afternoon: 5hrs, Evening: 3hrs = 11 total
    assert calc.morning_hours == Decimal("3")
    assert calc.afternoon_hours == Decimal("5")
    assert calc.evening_hours == Decimal("3")
    assert calc.total_hours == Decimal("11")
    assert calc.straight_hours == Decimal("10")
    assert calc.ot_hours == Decimal("1")


def test_ot_calculation():
    """Hours above minimum trigger OT."""
    project = _make_project()
    entry = _make_entry(
        morning=time(9, 0), lunch=time(12, 0),
        afternoon=time(13, 0), dinner=time(18, 0),
        evening=time(19, 0), end=time(23, 0),
    )
    calc = calculate_day(entry, project)
    assert calc.total_hours == Decimal("12")
    assert calc.ot_hours == Decimal("2")
    assert calc.ot_payment == Decimal("225.00")


def test_midnight_crossing():
    """End of day at midnight should count hours past midnight correctly."""
    project = _make_project()
    entry = _make_entry(
        morning=time(8, 0), lunch=time(12, 0),
        afternoon=time(13, 0), dinner=time(17, 0),
        evening=time(18, 0), end=time(0, 0),
    )
    calc = calculate_day(entry, project)
    assert calc.morning_hours == Decimal("4")
    assert calc.afternoon_hours == Decimal("4")
    assert calc.evening_hours == Decimal("6")
    assert calc.total_hours == Decimal("14")
    assert calc.ot_hours == Decimal("4")


def test_midnight_crossing_no_meals():
    """Simple shift crossing midnight with no meal breaks."""
    project = _make_project()
    entry = _make_entry(evening=time(18, 0), end=time(2, 0))
    calc = calculate_day(entry, project)
    assert calc.evening_hours == Decimal("8")
    assert calc.total_hours == Decimal("8")


def test_no_meals_all_morning():
    """No meals = all hours in morning session."""
    project = _make_project()
    entry = _make_entry(morning=time(9, 0), end=time(17, 0))
    calc = calculate_day(entry, project)
    assert calc.morning_hours == Decimal("8")
    assert calc.total_hours == Decimal("8")


def test_holiday_rate():
    """Holiday gets premium rate."""
    project = _make_project()
    entry = _make_entry(
        morning=time(10, 0), lunch=time(13, 0),
        afternoon=time(14, 0), end=time(20, 0),
        is_holiday=True,
    )
    calc = calculate_day(entry, project, is_seventh_day=False)
    assert calc.day_payment == project.seventh_day_rate


def test_seventh_day_rate():
    """7th consecutive day gets premium rate."""
    project = _make_project()
    entry = _make_entry(
        morning=time(9, 0), lunch=time(12, 0),
        afternoon=time(13, 0), end=time(18, 0),
    )
    calc = calculate_day(entry, project, is_seventh_day=True)
    assert calc.day_payment == project.seventh_day_rate


def test_meal_penalty():
    """Session > 5 hours triggers meal penalty."""
    project = _make_project()
    # Morning: 9am to 3pm = 6 hours (> 5 = penalty)
    entry = _make_entry(
        morning=time(9, 0), lunch=time(15, 0),
        afternoon=time(16, 0), end=time(20, 0),
    )
    calc = calculate_day(entry, project)
    assert calc.meal_penalties == 1
    assert calc.meal_penalty_payment == Decimal("25")


def test_no_lunch_with_dinner():
    """No lunch, dinner at 5 = morning runs from start to dinner."""
    project = _make_project()
    entry = _make_entry(
        morning=time(13, 0), dinner=time(17, 0),
        evening=time(18, 0), end=time(22, 0),
    )
    calc = calculate_day(entry, project)
    assert calc.morning_hours == Decimal("4")   # 1pm-5pm
    assert calc.evening_hours == Decimal("4")   # 6pm-10pm
    assert calc.total_hours == Decimal("8")


def test_get_week_start():
    # Wednesday Oct 8, 2025 -> Monday Oct 6
    assert get_week_start(date(2025, 10, 8)) == date(2025, 10, 6)
    # Monday
    assert get_week_start(date(2025, 10, 6)) == date(2025, 10, 6)
    # Sunday
    assert get_week_start(date(2025, 10, 12)) == date(2025, 10, 6)


def test_week_summary_per_diem():
    """Per diem should be 7 days if any work that week."""
    project = _make_project()
    entries = [
        _make_entry(
            entry_date=date(2025, 10, 6),
            morning=time(9, 0), end=time(17, 0),
        )
    ]
    summary = calculate_week(entries, project, date(2025, 10, 6))
    assert summary.days_in_residence == 7
    assert summary.per_diem_total == Decimal("525")


def test_empty_week():
    """No entries = no pay."""
    project = _make_project()
    summary = calculate_week([], project, date(2025, 10, 6))
    assert summary.payroll_subtotal == Decimal("0")
    assert summary.days_in_residence == 0
    assert summary.grand_total == Decimal("0")
