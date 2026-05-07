"""Terminal display formatting using Rich."""

from datetime import timedelta
from decimal import Decimal

from rich.console import Console
from rich.table import Table

from .models import DayCalculation, Project, SimpleMonthSummary, TimeEntry, WeekSummary

console = Console()

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _fmt_hours(h: Decimal) -> str:
    if h == 0:
        return ""
    normalized = h.normalize()
    return f"{normalized:f}"


def _fmt_money(m: Decimal) -> str:
    if m == 0:
        return ""
    return f"${m:,.2f}"


def _fmt_time(t) -> str:
    if t is None:
        return ""
    hour = t.hour
    minute = t.minute
    ampm = "AM" if hour < 12 else "PM"
    if hour == 0:
        hour = 12
    elif hour > 12:
        hour -= 12
    if minute:
        return f"{hour}:{minute:02d} {ampm}"
    return f"{hour} {ampm}"


def display_week(summary: WeekSummary, project: Project) -> None:
    """Display a weekly timesheet as a formatted table."""
    table = Table(title=f"{project.name} — Week of {summary.week_start.isoformat()}")

    table.add_column("", style="bold", width=16)
    for i, day_calc in enumerate(summary.days):
        d = summary.week_start + timedelta(days=i)
        label = f"{DAY_NAMES[i]} {d.month}/{d.day}"
        if day_calc.is_holiday:
            label += " [H]"
        if day_calc.is_seventh_day:
            label += " [7th]"
        if day_calc.entry and day_calc.entry.label:
            label += f"\n[italic]{day_calc.entry.label}[/italic]"
        style = "dim" if day_calc.total_hours == 0 else ""
        table.add_column(label, justify="right", style=style, min_width=10)
    table.add_column("Total", justify="right", style="bold", min_width=10)

    # Time entry rows
    def _get_time(d: DayCalculation, field: str) -> str:
        if d.entry:
            return _fmt_time(getattr(d.entry, field, None))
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
        table.add_row(
            label,
            *[_get_time(d, field) for d in summary.days],
            "",
        )
    table.add_section()

    # Session hours
    table.add_row(
        "Morning hrs",
        *[_fmt_hours(d.morning_hours) for d in summary.days],
        _fmt_hours(sum(d.morning_hours for d in summary.days)),
    )
    table.add_row(
        "Afternoon hrs",
        *[_fmt_hours(d.afternoon_hours) for d in summary.days],
        _fmt_hours(sum(d.afternoon_hours for d in summary.days)),
    )
    table.add_row(
        "Evening hrs",
        *[_fmt_hours(d.evening_hours) for d in summary.days],
        _fmt_hours(sum(d.evening_hours for d in summary.days)),
    )
    table.add_section()

    # Totals
    table.add_row(
        "Total hrs",
        *[_fmt_hours(d.total_hours) for d in summary.days],
        _fmt_hours(sum(d.total_hours for d in summary.days)),
        style="bold",
    )
    table.add_row(
        "Straight hrs",
        *[_fmt_hours(d.straight_hours) for d in summary.days],
        _fmt_hours(sum(d.straight_hours for d in summary.days)),
    )
    table.add_row(
        "OT hrs",
        *[_fmt_hours(d.ot_hours) for d in summary.days],
        _fmt_hours(sum(d.ot_hours for d in summary.days)),
    )
    table.add_section()

    # Payments
    table.add_row(
        "Day rate",
        *[_fmt_money(d.day_payment) for d in summary.days],
        _fmt_money(sum(d.day_payment for d in summary.days)),
    )
    table.add_row(
        "OT pay",
        *[_fmt_money(d.ot_payment) for d in summary.days],
        _fmt_money(sum(d.ot_payment for d in summary.days)),
    )
    table.add_row(
        "Meal penalties",
        *[str(d.meal_penalties) if d.meal_penalties else "" for d in summary.days],
        str(sum(d.meal_penalties for d in summary.days) or ""),
    )
    table.add_row(
        "Meal penalty $",
        *[_fmt_money(d.meal_penalty_payment) for d in summary.days],
        _fmt_money(sum(d.meal_penalty_payment for d in summary.days)),
    )
    table.add_section()

    table.add_row(
        "Daily total",
        *[_fmt_money(d.daily_total) for d in summary.days],
        _fmt_money(summary.payroll_subtotal),
        style="bold",
    )

    console.print(table)
    console.print()

    # Summary
    summary_table = Table(title="Weekly Summary", show_header=False, min_width=40)
    summary_table.add_column("Item", style="bold", min_width=25)
    summary_table.add_column("Amount", justify="right", min_width=12)

    summary_table.add_row("Payroll subtotal", f"${summary.payroll_subtotal:,.2f}")
    summary_table.add_row(
        f"Per diem ({summary.days_in_residence} days × ${project.per_diem})",
        f"${summary.per_diem_total:,.2f}",
    )
    summary_table.add_row("Kit fee", f"${summary.kit_fee:,.2f}")

    if summary.reimbursements:
        for r in summary.reimbursements:
            summary_table.add_row(f"  {r.description}", f"${r.amount:,.2f}")
        summary_table.add_row("Reimbursements total", f"${summary.reimbursement_total:,.2f}")

    summary_table.add_section()
    summary_table.add_row("GRAND TOTAL", f"${summary.grand_total:,.2f}", style="bold green")

    console.print(summary_table)


def display_simple_month(summary: SimpleMonthSummary, project: Project) -> None:
    """Display a simple monthly timesheet."""
    month_label = summary.month_start.strftime("%B %Y")
    table = Table(title=f"{project.name} — {month_label}")

    table.add_column("Date", style="bold", width=12)
    table.add_column("Description", min_width=30)
    table.add_column("Hours", justify="right", min_width=8)
    table.add_column("Cost", justify="right", min_width=12)

    for entry in summary.entries:
        d = entry.date
        date_str = f"{DAY_NAMES[d.weekday()]} {d.month}/{d.day}"
        table.add_row(date_str, entry.label, _fmt_hours(entry.hours), _fmt_money(entry.cost))

    if summary.reimbursements:
        table.add_section()
        for r in summary.reimbursements:
            d = r.date
            date_str = f"{DAY_NAMES[d.weekday()]} {d.month}/{d.day}"
            table.add_row(date_str, r.description, "", f"${r.amount:,.2f}")

    total_hours = sum(e.hours for e in summary.entries)
    table.add_section()
    table.add_row("", "Total", _fmt_hours(total_hours), f"${summary.grand_total:,.2f}", style="bold")

    console.print(table)
    console.print()

    # Summary breakdown
    summary_table = Table(title="Monthly Summary", show_header=False, min_width=40)
    summary_table.add_column("Item", style="bold", min_width=25)
    summary_table.add_column("Amount", justify="right", min_width=12)

    summary_table.add_row("Work total", f"${summary.entries_total:,.2f}")
    if summary.reimbursements:
        summary_table.add_row("Reimbursements", f"${summary.reimbursement_total:,.2f}")
    summary_table.add_section()
    summary_table.add_row("GRAND TOTAL", f"${summary.grand_total:,.2f}", style="bold green")

    console.print(summary_table)


def display_projects(projects: list[Project]) -> None:
    """Display a list of projects."""
    if not projects:
        console.print("[dim]No projects found. Create one with:[/dim] timetracker project new")
        return

    table = Table(title="Projects")
    table.add_column("Name", style="bold")
    table.add_column("Type", justify="center")
    table.add_column("Status", justify="center")
    table.add_column("Rate", justify="right")

    for p in projects:
        if p.current:
            status = "[green bold]● selected[/green bold]"
        elif p.active:
            status = "[dim]active[/dim]"
        else:
            status = "[dim red]closed[/dim red]"

        ptype = p.project_type
        if p.project_type == "simple":
            rate = f"${p.hourly_rate:,.2f}/hr"
        else:
            rate = f"${p.base_day_rate:,.2f}/day"

        table.add_row(p.name, ptype, status, rate)

    console.print(table)
