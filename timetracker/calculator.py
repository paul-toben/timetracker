"""Business logic for hour and pay calculations.

Matches the spreadsheet logic:
- Sessions: morning (morning_call→lunch), afternoon (afternoon_call→dinner),
  evening (evening_call→end_of_day)
- Straight time = min(total_hours, day_rate_minimum_hours)
- OT = max(0, total_hours - day_rate_minimum_hours)
- Meal penalty if any single session > 5 hours (capped at 5 penalties)
- 7th consecutive day and holidays get premium rates
"""

from datetime import date, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from .models import (
    DayCalculation, Project, Reimbursement, SimpleEntry, SimpleMonthSummary,
    TimeEntry, WeekSummary,
)

MAX_MEAL_PENALTIES = 5
MEAL_PENALTY_THRESHOLD = Decimal("5")
MEAL_PENALTY_AMOUNT = Decimal("25")  # per penalty, can be overridden


def _time_diff_hours(start: Optional[time], end: Optional[time]) -> Decimal:
    """Calculate hours between two times. Returns 0 if either is None.

    Handles midnight crossing: if end is earlier than start, treat end as next day.
    """
    if start is None or end is None:
        return Decimal("0")
    start_minutes = start.hour * 60 + start.minute
    end_minutes = end.hour * 60 + end.minute
    if end_minutes <= start_minutes:
        # Assume midnight crossing (e.g. 6 PM to 12 AM = 6 hours)
        end_minutes += 24 * 60
    diff = Decimal(end_minutes - start_minutes) / Decimal("60")
    return diff.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_day(
    entry: TimeEntry, project: Project, is_seventh_day: bool = False
) -> DayCalculation:
    """Calculate hours and pay for a single day."""
    calc = DayCalculation(date=entry.date)
    calc.entry = entry
    calc.is_holiday = entry.is_holiday
    calc.is_seventh_day = is_seventh_day

    # Calculate session hours
    # Morning: morning_call → lunch, or → dinner (if no lunch), or → end_of_day (if no breaks)
    if entry.morning_call:
        if entry.lunch:
            calc.morning_hours = _time_diff_hours(entry.morning_call, entry.lunch)
        elif entry.dinner:
            calc.morning_hours = _time_diff_hours(entry.morning_call, entry.dinner)
        elif entry.end_of_day:
            calc.morning_hours = _time_diff_hours(entry.morning_call, entry.end_of_day)

    # Afternoon: afternoon_call → dinner, or → end_of_day (if no dinner/evening)
    if entry.afternoon_call:
        if entry.dinner:
            calc.afternoon_hours = _time_diff_hours(entry.afternoon_call, entry.dinner)
        elif not entry.evening_call and entry.end_of_day:
            calc.afternoon_hours = _time_diff_hours(entry.afternoon_call, entry.end_of_day)

    calc.evening_hours = _time_diff_hours(entry.evening_call, entry.end_of_day)

    # Total hours
    calc.total_hours = calc.morning_hours + calc.afternoon_hours + calc.evening_hours

    if calc.total_hours == 0:
        return calc

    # Straight time and OT
    min_hours = project.day_rate_minimum_hours
    calc.straight_hours = min(calc.total_hours, min_hours)
    calc.ot_hours = max(Decimal("0"), calc.total_hours - min_hours)

    # Meal penalties: count sessions that exceed 5 hours
    penalties = 0
    for session_hours in [calc.morning_hours, calc.afternoon_hours, calc.evening_hours]:
        if session_hours > MEAL_PENALTY_THRESHOLD:
            penalties += 1
    calc.meal_penalties = min(penalties, MAX_MEAL_PENALTIES)

    # Pay calculations
    use_premium = is_seventh_day or entry.is_holiday
    if use_premium:
        calc.day_payment = project.seventh_day_rate
        calc.ot_payment = (calc.ot_hours * project.seventh_day_hourly).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    else:
        calc.day_payment = project.base_day_rate
        calc.ot_payment = (calc.ot_hours * project.ot_rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    calc.meal_penalty_payment = Decimal(calc.meal_penalties) * project.meal_penalty_amount
    calc.daily_total = calc.day_payment + calc.ot_payment + calc.meal_penalty_payment

    return calc


def get_week_start(d: date) -> date:
    """Get the Monday of the week containing the given date."""
    return d - timedelta(days=d.weekday())


def get_month_start(d: date) -> date:
    """Get the first day of the month containing the given date."""
    return d.replace(day=1)


def calculate_week(
    entries: list[TimeEntry],
    project: Project,
    week_start: date,
    reimbursements: Optional[list[Reimbursement]] = None,
) -> WeekSummary:
    """Calculate a full week summary (Mon-Sun)."""
    summary = WeekSummary(week_start=week_start)
    summary.reimbursements = reimbursements or []

    # Build a map of date -> entry
    entry_map: dict[date, TimeEntry] = {e.date: e for e in entries}

    # Determine which days have work (to find 7th consecutive day)
    days_worked = 0
    for i in range(7):
        d = week_start + timedelta(days=i)
        entry = entry_map.get(d)
        has_work = False
        if entry:
            # Check if any time fields are set
            has_work = any([
                entry.morning_call, entry.lunch, entry.afternoon_call,
                entry.dinner, entry.evening_call, entry.end_of_day,
            ])

        if has_work:
            days_worked += 1

        is_seventh = days_worked >= 7
        if entry and has_work:
            calc = calculate_day(entry, project, is_seventh_day=is_seventh)
        else:
            calc = DayCalculation(date=d)

        summary.days.append(calc)

    # Payroll subtotal
    summary.payroll_subtotal = sum(
        (d.daily_total for d in summary.days), Decimal("0")
    )

    # Days in residence = number of days in the week (Mon-Sun = 7 if working that week)
    # Convention: if any work happened, you're in residence all 7 days
    summary.days_in_residence = 7 if days_worked > 0 else 0
    summary.per_diem_total = project.per_diem * summary.days_in_residence
    summary.kit_fee = project.kit_fee if days_worked > 0 else Decimal("0")

    # Reimbursements
    summary.reimbursement_total = sum(
        (r.amount for r in summary.reimbursements), Decimal("0")
    )

    summary.grand_total = (
        summary.payroll_subtotal
        + summary.per_diem_total
        + summary.kit_fee
        + summary.reimbursement_total
    )

    return summary


def calculate_simple_month(
    entries: list[SimpleEntry],
    month_start: date,
    reimbursements: Optional[list[Reimbursement]] = None,
) -> SimpleMonthSummary:
    """Calculate a simple monthly summary."""
    summary = SimpleMonthSummary(month_start=month_start)
    summary.entries = entries
    summary.reimbursements = reimbursements or []

    summary.entries_total = sum((e.cost for e in entries), Decimal("0"))
    summary.reimbursement_total = sum(
        (r.amount for r in summary.reimbursements), Decimal("0")
    )
    summary.grand_total = summary.entries_total + summary.reimbursement_total

    return summary
