from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal
from typing import Optional


@dataclass
class PayeeInfo:
    name: str = ""
    address_line1: str = ""
    address_line2: str = ""
    phone: str = ""
    email: str = ""


@dataclass
class Project:
    id: Optional[int] = None
    name: str = ""
    project_type: str = "weekly"  # "weekly" or "simple"
    attention: str = ""
    company_name: str = ""  # used by simple invoice header
    address: str = ""
    city_state_zip: str = ""
    # Weekly project fields
    day_rate_minimum_hours: Decimal = Decimal("10")
    base_day_rate: Decimal = Decimal("0")
    ot_rate: Decimal = Decimal("0")
    seventh_day_rate: Decimal = Decimal("0")
    seventh_day_hourly: Decimal = Decimal("0")
    per_diem: Decimal = Decimal("0")
    kit_fee: Decimal = Decimal("0")
    meal_penalty_amount: Decimal = Decimal("25")
    # Simple project fields
    hourly_rate: Decimal = Decimal("0")
    active: bool = True    # open/ongoing (multiple can be active)
    current: bool = False  # the selected project commands operate on (only one)


@dataclass
class TimeEntry:
    id: Optional[int] = None
    project_id: Optional[int] = None
    date: Optional[date] = None
    morning_call: Optional[time] = None
    lunch: Optional[time] = None
    afternoon_call: Optional[time] = None
    dinner: Optional[time] = None
    evening_call: Optional[time] = None
    end_of_day: Optional[time] = None
    is_holiday: bool = False
    label: str = ""
    notes: str = ""


@dataclass
class Reimbursement:
    id: Optional[int] = None
    project_id: Optional[int] = None
    date: Optional[date] = None
    description: str = ""
    amount: Decimal = Decimal("0")


@dataclass
class DayCalculation:
    """Calculated values for a single day."""
    date: date = field(default_factory=date.today)
    morning_hours: Decimal = Decimal("0")
    afternoon_hours: Decimal = Decimal("0")
    evening_hours: Decimal = Decimal("0")
    total_hours: Decimal = Decimal("0")
    straight_hours: Decimal = Decimal("0")
    ot_hours: Decimal = Decimal("0")
    meal_penalties: int = 0
    is_seventh_day: bool = False
    is_holiday: bool = False
    day_payment: Decimal = Decimal("0")
    ot_payment: Decimal = Decimal("0")
    meal_penalty_payment: Decimal = Decimal("0")
    daily_total: Decimal = Decimal("0")
    entry: Optional["TimeEntry"] = None


@dataclass
class WeekSummary:
    """Summary for an entire week."""
    week_start: date = field(default_factory=date.today)
    days: list[DayCalculation] = field(default_factory=list)
    payroll_subtotal: Decimal = Decimal("0")
    days_in_residence: int = 0
    per_diem_total: Decimal = Decimal("0")
    kit_fee: Decimal = Decimal("0")
    reimbursement_total: Decimal = Decimal("0")
    reimbursements: list[Reimbursement] = field(default_factory=list)
    grand_total: Decimal = Decimal("0")


@dataclass
class SimpleEntry:
    id: Optional[int] = None
    project_id: Optional[int] = None
    date: Optional[date] = None
    hours: Decimal = Decimal("0")
    label: str = ""
    cost: Decimal = Decimal("0")


@dataclass
class SimpleMonthSummary:
    month_start: date = field(default_factory=date.today)
    entries: list[SimpleEntry] = field(default_factory=list)
    entries_total: Decimal = Decimal("0")
    reimbursements: list[Reimbursement] = field(default_factory=list)
    reimbursement_total: Decimal = Decimal("0")
    grand_total: Decimal = Decimal("0")
