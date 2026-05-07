"""Click-based CLI entry point for timetracker."""

import click
import platform
import shlex
import subprocess
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import questionary
from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import HTML

from . import db
from .calculator import calculate_simple_month, calculate_week, get_month_start, get_week_start
from .display import console, display_projects, display_simple_month, display_week
from .invoice import generate_invoice, generate_simple_invoice
from .models import PayeeInfo, Project, Reimbursement, SimpleEntry, TimeEntry
from .parser import parse_multi_day, parse_simple_entry, parse_time_entry

_DAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _fmtdate(d: date) -> str:
    return f"{_DAY_ABBR[d.weekday()]} {d}"


@click.group(invoke_without_command=True)
@click.pass_context
def cli(ctx):
    """Time tracker and invoice generator for freelance work."""
    if ctx.invoked_subcommand is None:
        _interactive_session()


# --- Setup ---

@cli.command()
def setup():
    """Set up your payee info (name, address, phone, email)."""
    conn = db.get_connection()
    existing = db.get_payee_info(conn)

    def prompt_with_default(label, default=""):
        val = click.prompt(label, default=default, show_default=bool(default))
        return val

    console.print("[bold]Payee Info Setup[/bold]")
    info = PayeeInfo(
        name=prompt_with_default("Name", existing.name if existing else ""),
        address_line1=prompt_with_default("Address line 1", existing.address_line1 if existing else ""),
        address_line2=prompt_with_default("Address line 2 (city, state, zip)", existing.address_line2 if existing else ""),
        phone=prompt_with_default("Phone", existing.phone if existing else ""),
        email=prompt_with_default("Email", existing.email if existing else ""),
    )
    db.save_payee_info(conn, info)
    conn.close()
    console.print("[green]Payee info saved.[/green]")


# --- Project ---

@cli.group()
def project():
    """Manage projects."""
    pass


def _prompt_step(label: str, default: str = "") -> str:
    """Prompt for a value. Returns the raw string, or raises _GoBack."""
    val = click.prompt(label, default=default, show_default=bool(default))
    if val == "<":
        raise _GoBack()
    return val


class _GoBack(Exception):
    pass


def _compute_rate_defaults(values: dict) -> dict:
    """Compute suggested defaults for rate fields based on base_day_rate."""
    defaults = {}
    base = values.get("base_day_rate")
    if base:
        base_d = Decimal(base)
        defaults["ot_rate"] = str((base_d / 10 * Decimal("1.5")).quantize(Decimal("0.01")))
        defaults["seventh_day_rate"] = str((base_d * Decimal("1.5")).quantize(Decimal("0.01")))
        defaults["seventh_day_hourly"] = str((base_d / 10 * 2).quantize(Decimal("0.01")))
    return defaults


@project.command("new")
def project_new():
    """Create a new project interactively. Type < to go back a field."""
    conn = db.get_connection()
    console.print("[bold]New Project[/bold] [dim](type < to go back)[/dim]")

    # First ask project type
    project_type = click.prompt(
        "Project type", type=click.Choice(["weekly", "simple"], case_sensitive=False),
        default="weekly",
    )

    if project_type == "simple":
        fields = [
            ("name", "Project name", ""),
            ("attention", "Attention (recipient name)", ""),
            ("company_name", "Company name", ""),
            ("address", "Address", ""),
            ("city_state_zip", "City, State, Zip", ""),
            ("hourly_rate", "Hourly rate ($)", ""),
        ]
    else:
        fields = [
            ("name", "Project name", ""),
            ("attention", "Attention (recipient name)", ""),
            ("address", "Address", ""),
            ("city_state_zip", "City, State, Zip", ""),
            ("min_hours", "Day rate minimum hours", "10"),
            ("base_day_rate", "Base day rate ($)", ""),
            ("ot_rate", "OT hourly rate ($)", ""),
            ("seventh_day_rate", "7th day / holiday day rate ($)", ""),
            ("seventh_day_hourly", "7th day / holiday OT hourly ($)", ""),
            ("per_diem", "Per diem ($)", "0"),
            ("kit_fee", "Kit fee ($)", "0"),
            ("meal_penalty_amount", "Meal penalty amount ($)", "25"),
        ]

    values: dict[str, str] = {}
    step = 0

    while step < len(fields):
        key, label, default = fields[step]

        # Use computed defaults for rate fields when available
        if project_type == "weekly":
            rate_defaults = _compute_rate_defaults(values)
            if key in rate_defaults and not values.get(key):
                default = rate_defaults[key]

        # Show previously entered value as default when going back
        if key in values:
            default = values[key]

        try:
            values[key] = _prompt_step(label, default)
            step += 1
        except _GoBack:
            if step > 0:
                step -= 1
            else:
                console.print("[dim]Already at the first field.[/dim]")

    if project_type == "simple":
        proj = Project(
            name=values["name"],
            project_type="simple",
            attention=values["attention"],
            company_name=values.get("company_name", ""),
            address=values["address"],
            city_state_zip=values["city_state_zip"],
            hourly_rate=Decimal(values["hourly_rate"]),
            active=True,
        )
    else:
        proj = Project(
            name=values["name"],
            project_type="weekly",
            attention=values["attention"],
            address=values["address"],
            city_state_zip=values["city_state_zip"],
            day_rate_minimum_hours=Decimal(values["min_hours"]),
            base_day_rate=Decimal(values["base_day_rate"]),
            ot_rate=Decimal(values["ot_rate"]),
            seventh_day_rate=Decimal(values["seventh_day_rate"]),
            seventh_day_hourly=Decimal(values["seventh_day_hourly"]),
            per_diem=Decimal(values["per_diem"]),
            kit_fee=Decimal(values["kit_fee"]),
            meal_penalty_amount=Decimal(values["meal_penalty_amount"]),
            active=True,
        )

    db.create_project(conn, proj)
    proj_created = db.get_project_by_name(conn, values["name"])
    if proj_created:
        db.set_current_project(conn, proj_created.id)

    conn.close()
    console.print(f"[green]Project '{values['name']}' created and selected.[/green]")


@project.command("list")
def project_list():
    """List active projects and select one."""
    conn = db.get_connection()
    selected = _select_project_interactive(conn)
    if selected:
        db.set_current_project(conn, selected.id)
        console.print(f"[green]Selected project: '{selected.name}'[/green]")
    conn.close()


@project.command("use")
@click.argument("name", required=False)
def project_use(name):
    """Select a project as the current one."""
    conn = db.get_connection()

    if not name:
        selected = _select_project_interactive(conn)
        if selected:
            db.set_current_project(conn, selected.id)
            console.print(f"[green]Selected project: '{selected.name}'[/green]")
        conn.close()
        return

    proj = db.get_project_by_name(conn, name)
    if not proj:
        console.print(f"[red]Project '{name}' not found.[/red]")
        conn.close()
        raise SystemExit(1)

    if not proj.active:
        console.print(f"[yellow]'{proj.name}' is closed. Reopen it first:[/yellow] timetracker project open \"{proj.name}\"")
        conn.close()
        raise SystemExit(1)

    db.set_current_project(conn, proj.id)
    conn.close()
    console.print(f"[green]Selected project: '{proj.name}'[/green]")


@project.command("close")
@click.argument("name")
def project_close(name):
    """Close/archive a finished project."""
    conn = db.get_connection()
    proj = db.get_project_by_name(conn, name)
    if not proj:
        console.print(f"[red]Project '{name}' not found.[/red]")
        conn.close()
        raise SystemExit(1)

    db.close_project(conn, proj.id)
    conn.close()
    console.print(f"[green]Project '{proj.name}' closed.[/green]")


@project.command("open")
@click.argument("name")
def project_open(name):
    """Reopen a closed project."""
    conn = db.get_connection()
    proj = db.get_project_by_name(conn, name)
    if not proj:
        console.print(f"[red]Project '{name}' not found.[/red]")
        conn.close()
        raise SystemExit(1)

    db.reopen_project(conn, proj.id)
    conn.close()
    console.print(f"[green]Project '{proj.name}' reopened.[/green]")


# --- Log ---

@cli.command()
@click.argument("times", required=False)
@click.option("--date", "-d", "date_str", default=None, help="Date (YYYY-MM-DD), defaults to today")
@click.option("--holiday", is_flag=True, help="Mark as holiday")
@click.option("--notes", "-n", default="", help="Notes for this entry")
def log(times, date_str, holiday, notes):
    """Log hours using natural language. Supports day-of-week references.

    Run with no arguments for interactive mode.

    Weekly project examples:
        timetracker log "9am to 11pm, lunch at noon, dinner at 6"
        timetracker log "mon and tue off. wed 8am to 5pm, lunch from 1 to 2"

    Simple project examples:
        timetracker log "8 hours :: Onsite"
        timetracker log "march 3 1 hour :: Onboarding"
        timetracker log "mon 4.5 hours :: Drafting"
    """
    conn = db.get_connection()
    proj = db.get_active_project(conn)
    if not proj:
        console.print("[red]No active project. Run:[/red] timetracker project use <name>")
        conn.close()
        raise SystemExit(1)

    if proj.project_type == "simple":
        if times:
            ref_date = _parse_ref_date(date_str)
            _log_simple(conn, proj, times, ref_date)
        else:
            _log_simple_interactive(conn, proj)
    else:
        if times:
            ref_date = _parse_ref_date(date_str)
            _log_text(conn, proj, times, ref_date, holiday, notes)
        else:
            _log_interactive(conn, proj)

    conn.close()


def _parse_ref_date(date_str: str | None) -> date:
    if date_str:
        try:
            return date.fromisoformat(date_str)
        except ValueError:
            console.print(f"[red]Invalid date format: {date_str}. Use YYYY-MM-DD.[/red]")
            raise SystemExit(1)
    return date.today()


def _parse_week_arg(week_date: str | None) -> date:
    """Parse a week argument: 'last', 'next', YYYY-MM-DD, or None (today)."""
    if not week_date:
        return date.today()
    arg = week_date.strip().lower()
    if arg in ('last', 'prev', 'previous'):
        return date.today() - timedelta(days=7)
    if arg == 'next':
        return date.today() + timedelta(days=7)
    try:
        return date.fromisoformat(week_date)
    except ValueError:
        console.print(f"[red]Invalid date: {week_date}. Use YYYY-MM-DD, 'last', or 'next'.[/red]")
        raise SystemExit(1)


def _parse_month_arg(month_str: str | None) -> date:
    """Parse a month argument: 'last', 'next', YYYY-MM-DD, YYYY-MM, or None (today)."""
    if not month_str:
        return date.today()
    arg = month_str.strip().lower()
    if arg in ('last', 'prev', 'previous'):
        today = date.today()
        first = today.replace(day=1)
        return (first - timedelta(days=1)).replace(day=1)
    if arg == 'next':
        today = date.today()
        if today.month == 12:
            return date(today.year + 1, 1, 1)
        return date(today.year, today.month + 1, 1)
    # Try YYYY-MM format
    try:
        parts = arg.split("-")
        if len(parts) == 2:
            return date(int(parts[0]), int(parts[1]), 1)
    except (ValueError, IndexError):
        pass
    # Try YYYY-MM-DD
    try:
        return date.fromisoformat(month_str)
    except ValueError:
        console.print(f"[red]Invalid date: {month_str}. Use YYYY-MM-DD, YYYY-MM, 'last', or 'next'.[/red]")
        raise SystemExit(1)


def _log_simple(conn, proj, times: str, ref_date: date):
    """Parse and save a simple time entry."""
    parsed = parse_simple_entry(times, ref_date)
    entry_date = parsed.entry_date or ref_date

    # Handle delete/clear
    if parsed.is_delete:
        if parsed.label:
            deleted = db.delete_simple_entry(conn, proj.id, entry_date, parsed.label)
            console.print(f"[dim]{_fmtdate(entry_date)} :: {parsed.label} — cleared ({deleted} entry)[/dim]")
        else:
            deleted = db.delete_simple_entries_for_date(conn, proj.id, entry_date)
            console.print(f"[dim]{_fmtdate(entry_date)} — cleared ({deleted} entries)[/dim]")
        return

    if parsed.hours == 0:
        console.print("[red]Could not parse hours. Use format: '8 hours :: Label'[/red]")
        console.print("[dim]Or with date: 'march 3 8 hours :: Label', 'mon 8 hours :: Label'[/dim]")
        console.print("[dim]To delete: 'march 3 delete' or 'march 3 delete :: Label'[/dim]")
        return

    cost = (parsed.hours * proj.hourly_rate).quantize(Decimal("0.01"))
    entry = SimpleEntry(
        project_id=proj.id,
        date=entry_date,
        hours=parsed.hours,
        label=parsed.label,
        cost=cost,
    )
    db.save_simple_entry(conn, entry)
    console.print(
        f"[green]Logged {parsed.hours} hours"
        f"{' :: ' + parsed.label if parsed.label else ''}"
        f" (${cost:,.2f}) for {_fmtdate(entry_date)}[/green]"
    )


def _show_month(conn, proj, ms):
    """Helper to display the current month."""
    entries = db.get_simple_entries_for_month(conn, proj.id, ms)
    reimbursements = db.get_reimbursements_for_month(conn, proj.id, ms)
    summary = calculate_simple_month(entries, ms, reimbursements)
    display_simple_month(summary, proj)


def _log_simple_interactive(conn, proj):
    """Interactive logging mode for simple projects."""
    ref_date = date.today()
    ms = get_month_start(ref_date)

    console.print(f"[bold]Interactive log — {proj.name} (simple)[/bold]")
    console.print(f"[dim]Format: '8 hours :: Label', 'march 3 8 hours :: Label', 'mon 4 hrs :: Label'[/dim]")
    console.print(f"[dim]Commands: 'done', 'month next/last/YYYY-MM'[/dim]")
    console.print()

    _show_month(conn, proj, ms)
    console.print()

    session = PromptSession()
    while True:
        try:
            text = session.prompt(HTML("<b><cyan>&gt; </cyan></b>")).strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break

        if not text or text.lower() == 'done':
            break

        # Switch month
        if text.lower().startswith('month '):
            arg = text.split(None, 1)[1].strip()
            try:
                ms = get_month_start(_parse_month_arg(arg))
                ref_date = ms
            except SystemExit:
                continue
            console.print()
            _show_month(conn, proj, ms)
            console.print()
            continue

        _log_simple(conn, proj, text, ref_date)
        console.print()
        _show_month(conn, proj, ms)
        console.print()


def _log_text(conn, proj, times: str, ref_date: date, holiday: bool, notes: str):
    """Parse and save time entry text."""
    day_entries = parse_multi_day(times, ref_date)

    for day_entry in day_entries:
        # Handle "same as <day>" references
        if day_entry.copy_from:
            source = db.get_time_entry(conn, proj.id, day_entry.copy_from)
            if not source:
                console.print(
                    f"[red]{_fmtdate(day_entry.date)} — no entry found for "
                    f"{_fmtdate(day_entry.copy_from)} to copy[/red]"
                )
                continue
            entry = TimeEntry(
                project_id=proj.id,
                date=day_entry.date,
                morning_call=source.morning_call,
                lunch=source.lunch,
                afternoon_call=source.afternoon_call,
                dinner=source.dinner,
                evening_call=source.evening_call,
                end_of_day=source.end_of_day,
                is_holiday=source.is_holiday,
                label=source.label,
                notes=source.notes,
            )
            db.save_time_entry(conn, entry)
            console.print(
                f"[green]{_fmtdate(day_entry.date)} — copied from "
                f"{_fmtdate(day_entry.copy_from)}[/green]"
            )
            continue

        if day_entry.is_off:
            db.delete_time_entry(conn, proj.id, day_entry.date)
            console.print(f"[dim]{_fmtdate(day_entry.date)} — cleared[/dim]")
            continue

        parsed = day_entry.times
        if not any([parsed.morning_call, parsed.lunch, parsed.afternoon_call,
                     parsed.dinner, parsed.evening_call, parsed.end_of_day]):
            db.delete_time_entry(conn, proj.id, day_entry.date)
            console.print(f"[dim]{_fmtdate(day_entry.date)} — cleared[/dim]")
            continue

        entry = TimeEntry(
            project_id=proj.id,
            date=day_entry.date,
            morning_call=parsed.morning_call,
            lunch=parsed.lunch,
            afternoon_call=parsed.afternoon_call,
            dinner=parsed.dinner,
            evening_call=parsed.evening_call,
            end_of_day=parsed.end_of_day,
            is_holiday=holiday,
            label=day_entry.label,
            notes=notes,
        )

        db.save_time_entry(conn, entry)
        _print_logged_entry(day_entry.date, proj.name, parsed, holiday, day_entry.label)


def _show_week(conn, proj, ws):
    """Helper to display the current week."""
    from .calculator import calculate_week
    from .display import display_week
    entries = db.get_time_entries_for_week(conn, proj.id, ws)
    reimbursements = db.get_reimbursements_for_week(conn, proj.id, ws)
    summary = calculate_week(entries, proj, ws, reimbursements)
    display_week(summary, proj)


def _log_interactive(conn, proj):
    """Interactive logging mode — loop prompting for entries."""
    from .calculator import get_week_start

    ref_date = date.today()
    ws = get_week_start(ref_date)

    console.print(f"[bold]Interactive log — {proj.name}[/bold]")
    console.print(f"[dim]Commands: 'done' to finish, 'week next/last/YYYY-MM-DD' to switch weeks[/dim]")
    console.print(f"[dim]Prefix with 'holiday' for holiday rate[/dim]")
    console.print()

    _show_week(conn, proj, ws)
    console.print()

    session = PromptSession()
    while True:
        try:
            text = session.prompt(HTML("<b><cyan>&gt; </cyan></b>")).strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break

        if not text or text.lower() == 'done':
            break

        # Switch week
        if text.lower().startswith('week '):
            arg = text.split(None, 1)[1].strip().lower()
            if arg == 'next':
                ws = ws + timedelta(days=7)
                ref_date = ws
            elif arg in ('last', 'prev', 'previous'):
                ws = ws - timedelta(days=7)
                ref_date = ws
            else:
                try:
                    ref_date = date.fromisoformat(arg)
                    ws = get_week_start(ref_date)
                except ValueError:
                    console.print("[red]Use: week next, week last, or week YYYY-MM-DD[/red]")
                    continue
            console.print()
            _show_week(conn, proj, ws)
            console.print()
            continue

        # Toggle holiday for next entry
        is_holiday = False
        if text.lower().startswith('holiday '):
            is_holiday = True
            text = text[8:]

        _log_text(conn, proj, text, ref_date, is_holiday, "")
        console.print()
        _show_week(conn, proj, ws)
        console.print()


def _print_logged_entry(entry_date, proj_name, parsed, holiday, entry_label=""):
    """Print confirmation of a logged entry."""
    console.print(f"[green]Logged for {_fmtdate(entry_date)} on '{proj_name}':[/green]")
    if entry_label:
        console.print(f"  Label: {entry_label}")
    fields = [
        ("Morning call", parsed.morning_call),
        ("Lunch", parsed.lunch),
        ("Afternoon call", parsed.afternoon_call),
        ("Dinner", parsed.dinner),
        ("Evening call", parsed.evening_call),
        ("End of day", parsed.end_of_day),
    ]
    for field_label, val in fields:
        if val:
            h = val.hour
            m = val.minute
            ampm = "AM" if h < 12 else "PM"
            if h == 0:
                h = 12
            elif h > 12:
                h -= 12
            time_str = f"{h}:{m:02d} {ampm}" if m else f"{h} {ampm}"
            console.print(f"  {field_label}: {time_str}")
    if holiday:
        console.print("  [yellow]Holiday[/yellow]")


# --- Week / Month ---

@cli.command()
@click.argument("week_date", required=False)
def week(week_date):
    """Show the weekly timesheet (weekly projects).

    Pass a date (YYYY-MM-DD), 'last', 'next', or omit for current week.
    """
    conn = db.get_connection()
    proj = db.get_active_project(conn)
    if not proj:
        console.print("[red]No active project. Run:[/red] timetracker project use <name>")
        conn.close()
        raise SystemExit(1)

    if proj.project_type == "simple":
        console.print("[yellow]This is a simple project. Use:[/yellow] timetracker month")
        conn.close()
        return

    ref_date = _parse_week_arg(week_date)

    ws = get_week_start(ref_date)
    entries = db.get_time_entries_for_week(conn, proj.id, ws)
    reimbursements = db.get_reimbursements_for_week(conn, proj.id, ws)
    conn.close()

    summary = calculate_week(entries, proj, ws, reimbursements)
    display_week(summary, proj)


@cli.command()
@click.argument("month_date", required=False)
def month(month_date):
    """Show the monthly timesheet (simple projects).

    Pass a date (YYYY-MM-DD), YYYY-MM, 'last', 'next', or omit for current month.
    """
    conn = db.get_connection()
    proj = db.get_active_project(conn)
    if not proj:
        console.print("[red]No active project. Run:[/red] timetracker project use <name>")
        conn.close()
        raise SystemExit(1)

    if proj.project_type != "simple":
        console.print("[yellow]This is a weekly project. Use:[/yellow] timetracker week")
        conn.close()
        return

    ref_date = _parse_month_arg(month_date)
    ms = get_month_start(ref_date)
    entries = db.get_simple_entries_for_month(conn, proj.id, ms)
    reimbursements = db.get_reimbursements_for_month(conn, proj.id, ms)
    conn.close()

    summary = calculate_simple_month(entries, ms, reimbursements)
    display_simple_month(summary, proj)


# --- Clear ---

@cli.command()
@click.argument("period", required=False)
def clear(period):
    """Clear all time entries for a period.

    Weekly projects: clears a week. Simple projects: clears a month.
    Pass a date, 'last', 'next', or omit for current period.
    """
    conn = db.get_connection()
    proj = db.get_active_project(conn)
    if not proj:
        console.print("[red]No active project. Run:[/red] timetracker project use <name>")
        conn.close()
        raise SystemExit(1)

    if proj.project_type == "simple":
        ref_date = _parse_month_arg(period)
        ms = get_month_start(ref_date)
        month_label = ms.strftime("%B %Y")
        click.confirm(
            f"Clear all entries for {month_label} on '{proj.name}'?", abort=True
        )
        deleted = db.delete_simple_entries_for_month(conn, proj.id, ms)
        conn.close()
        console.print(f"[green]Cleared {deleted} entries for {month_label}.[/green]")
    else:
        ref_date = _parse_week_arg(period)
        ws = get_week_start(ref_date)
        click.confirm(
            f"Clear all time entries for week of {_fmtdate(ws)} on '{proj.name}'?", abort=True
        )
        deleted = db.delete_time_entries_for_week(conn, proj.id, ws)
        conn.close()
        console.print(f"[green]Cleared {deleted} entries for week of {_fmtdate(ws)}.[/green]")


def _compose_email_with_attachment(file_path: Path, subject: str = ""):
    """Open Mimestream with a new email draft containing the invoice as an attachment."""
    if platform.system() != "Darwin":
        return
    abs_path = str(file_path.resolve())
    subprocess.Popen(["open", "-a", "Mimestream", abs_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# --- Invoice ---

@cli.command()
@click.argument("period", required=False)
@click.option("--output", "-o", default=None, help="Output file path")
def invoice(period, output):
    """Generate a PDF invoice.

    Weekly projects: invoice a week. Simple projects: invoice a month.
    Pass a date, 'last', 'next', or omit for current period.
    """
    conn = db.get_connection()
    proj = db.get_active_project(conn)
    if not proj:
        console.print("[red]No active project. Run:[/red] timetracker project use <name>")
        conn.close()
        raise SystemExit(1)

    payee = db.get_payee_info(conn)
    if not payee:
        console.print("[red]No payee info. Run:[/red] timetracker setup")
        conn.close()
        raise SystemExit(1)

    if proj.project_type == "simple":
        ref_date = _parse_month_arg(period)
        ms = get_month_start(ref_date)
        entries = db.get_simple_entries_for_month(conn, proj.id, ms)
        reimbursements = db.get_reimbursements_for_month(conn, proj.id, ms)
        conn.close()

        summary = calculate_simple_month(entries, ms, reimbursements)
        month_label = ms.strftime("%Y-%m")

        if output:
            out_path = Path(output)
        else:
            out_path = Path(f"Toben_Invoice_{proj.name.replace(' ', '_')}_{month_label}.pdf")

        generate_simple_invoice(payee, proj, summary, out_path)
    else:
        ref_date = _parse_week_arg(period)
        ws = get_week_start(ref_date)
        entries = db.get_time_entries_for_week(conn, proj.id, ws)
        reimbursements = db.get_reimbursements_for_week(conn, proj.id, ws)
        conn.close()

        summary = calculate_week(entries, proj, ws, reimbursements)

        if output:
            out_path = Path(output)
        else:
            out_path = Path(f"Toben_Invoice_{proj.name.replace(' ', '_')}_{ws.isoformat()}.pdf")

        generate_invoice(payee, proj, summary, out_path)

    console.print(f"[green]Invoice generated:[/green] {out_path.resolve()}")

    if click.confirm("Compose email with invoice attached?", default=False):
        _compose_email_with_attachment(out_path, subject=f"Invoice — {proj.name}")


# --- Reimburse ---

@cli.command()
@click.argument("description")
@click.argument("amount")
@click.option("--date", "-d", "date_str", default=None, help="Date (YYYY-MM-DD), defaults to today")
def reimburse(description, amount, date_str):
    """Add a reimbursement to the active project.

    Example: timetracker reimburse "Hotel" 6837.48 --date 2025-10-01
    """
    conn = db.get_connection()
    proj = db.get_active_project(conn)
    if not proj:
        console.print("[red]No active project. Run:[/red] timetracker project use <name>")
        conn.close()
        raise SystemExit(1)

    try:
        amt = Decimal(amount)
    except InvalidOperation:
        console.print(f"[red]Invalid amount: {amount}[/red]")
        conn.close()
        raise SystemExit(1)

    if date_str:
        try:
            r_date = date.fromisoformat(date_str)
        except ValueError:
            console.print(f"[red]Invalid date: {date_str}. Use YYYY-MM-DD.[/red]")
            conn.close()
            raise SystemExit(1)
    else:
        r_date = date.today()

    r = Reimbursement(
        project_id=proj.id,
        date=r_date,
        description=description,
        amount=amt,
    )
    db.save_reimbursement(conn, r)
    conn.close()
    console.print(f"[green]Reimbursement added:[/green] {description} — ${amt:,.2f} on {_fmtdate(r_date)}")


# --- Interactive Session ---

def _select_project_interactive(conn, *, closed=False):
    """Show arrow-key project selector. Returns selected Project or None.

    If closed=True, shows closed projects instead of active ones.
    """
    if closed:
        projects = [p for p in db.get_all_projects(conn) if not p.active]
        if not projects:
            console.print("[yellow]No closed projects.[/yellow]")
            return None
        prompt_text = "Select a closed project to reopen:"
    else:
        projects = db.get_active_projects(conn)
        if not projects:
            console.print("[yellow]No active projects. Create one with 'project new'.[/yellow]")
            return None
        prompt_text = "Select a project:"

    choices = []
    for p in projects:
        if p.project_type == "simple":
            label = f"{p.name} (simple, ${p.hourly_rate}/hr)"
        else:
            label = f"{p.name} (weekly, ${p.base_day_rate}/day)"
        choices.append(questionary.Choice(title=label, value=p))

    selected = questionary.select(
        prompt_text,
        choices=choices,
    ).ask()

    return selected


def _show_current_view(conn, proj, period_start):
    """Display the current period view based on project type."""
    console.print()
    if proj.project_type == "simple":
        _show_month(conn, proj, period_start)
    else:
        _show_week(conn, proj, period_start)
    console.print()


def _show_help(proj):
    """Show context-aware help for the interactive session."""
    console.print()
    console.print("[bold]Commands:[/bold]")
    console.print()

    if proj and proj.project_type == "simple":
        console.print("  [cyan]<time entry>[/cyan]    Log hours: '8 hours :: Label', 'march 3 4 hrs :: Task'")
    elif proj:
        console.print("  [cyan]<time entry>[/cyan]    Log hours: '9am to 5pm, lunch at noon'")
        console.print("                  Multi-day: 'mon and tue 9am to 5pm'")
        console.print("                  Prefix with 'holiday' for holiday rate")

    console.print()
    console.print("  [cyan]week[/cyan] [arg]      Show/navigate weeks (next, last, YYYY-MM-DD)")
    console.print("  [cyan]month[/cyan] [arg]     Show/navigate months (next, last, YYYY-MM)")
    console.print()
    console.print("  [cyan]project list[/cyan]    Select project (arrow keys)")
    console.print("  [cyan]project use[/cyan]     Select project (arrow keys)")
    console.print("  [cyan]project use[/cyan] X   Switch to project X")
    console.print("  [cyan]project new[/cyan]     Create a new project")
    console.print("  [cyan]project close[/cyan]   Close/archive a project (arrow keys)")
    console.print("  [cyan]project open[/cyan]    Reopen a closed project (arrow keys)")
    console.print()
    console.print("  [cyan]invoice[/cyan] [arg]   Generate PDF invoice for current period")
    console.print("  [cyan]reimburse[/cyan] 500 :: Flight  or  reimburse \"Flight\" 500 [--date YYYY-MM-DD]")
    console.print("  [cyan]clear[/cyan] [arg]     Clear entries for a period (with confirmation)")
    console.print("  [cyan]setup[/cyan]           Set up payee info")
    console.print()
    console.print("  [cyan]help[/cyan]            Show this help")
    console.print("  [cyan]done[/cyan]            Exit session")
    console.print()


def _handle_invoice(conn, proj, period_arg):
    """Generate an invoice from within the session."""
    payee = db.get_payee_info(conn)
    if not payee:
        console.print("[red]No payee info. Run 'setup' first.[/red]")
        return

    if proj.project_type == "simple":
        try:
            ref_date = _parse_month_arg(period_arg)
        except SystemExit:
            return
        ms = get_month_start(ref_date)
        entries = db.get_simple_entries_for_month(conn, proj.id, ms)
        reimbursements = db.get_reimbursements_for_month(conn, proj.id, ms)
        summary = calculate_simple_month(entries, ms, reimbursements)
        month_label = ms.strftime("%Y-%m")
        out_path = Path(f"Toben_Invoice_{proj.name.replace(' ', '_')}_{month_label}.pdf")
        generate_simple_invoice(payee, proj, summary, out_path)
    else:
        try:
            ref_date = _parse_week_arg(period_arg)
        except SystemExit:
            return
        ws = get_week_start(ref_date)
        entries = db.get_time_entries_for_week(conn, proj.id, ws)
        reimbursements = db.get_reimbursements_for_week(conn, proj.id, ws)
        summary = calculate_week(entries, proj, ws, reimbursements)
        out_path = Path(f"Toben_Invoice_{proj.name.replace(' ', '_')}_{ws.isoformat()}.pdf")
        generate_invoice(payee, proj, summary, out_path)

    console.print(f"[green]Invoice generated:[/green] {out_path.resolve()}")

    if questionary.confirm("Compose email with invoice attached?", default=False).ask():
        _compose_email_with_attachment(out_path, subject=f"Invoice — {proj.name}")


def _handle_reimburse(conn, proj, text):
    """Parse and add a reimbursement.

    Supports two formats:
        reimburse "desc" amount [--date YYYY-MM-DD]
        reimburse amount :: desc [--date YYYY-MM-DD]
    """
    # Strip leading "reimburse " prefix
    args_text = text.split(None, 1)
    if len(args_text) < 2:
        console.print("[red]Usage: reimburse 500 :: Flight  or  reimburse \"Flight\" 500 [--date YYYY-MM-DD][/red]")
        return

    remainder = args_text[1]

    # Check for :: syntax: reimburse amount :: description [--date ...]
    if "::" in remainder:
        before_label, _, after_label = remainder.partition("::")
        before_label = before_label.strip()
        after_label = after_label.strip()

        # before_label is the amount, after_label is "description [--date ...]"
        try:
            amt = Decimal(before_label)
        except InvalidOperation:
            console.print(f"[red]Invalid amount: {before_label}[/red]")
            return

        # Parse description and optional --date from after_label
        try:
            after_tokens = shlex.split(after_label)
        except ValueError as e:
            console.print(f"[red]Parse error: {e}[/red]")
            return

        if not after_tokens:
            console.print("[red]Missing description after '::'[/red]")
            return

        # Collect description tokens until we hit --date/-d
        desc_parts = []
        r_date = date.today()
        i = 0
        while i < len(after_tokens):
            if after_tokens[i] in ("--date", "-d") and i + 1 < len(after_tokens):
                try:
                    r_date = date.fromisoformat(after_tokens[i + 1])
                except ValueError:
                    console.print(f"[red]Invalid date: {after_tokens[i + 1]}. Use YYYY-MM-DD.[/red]")
                    return
                i += 2
            else:
                desc_parts.append(after_tokens[i])
                i += 1

        description = " ".join(desc_parts)
    else:
        # Original format: reimburse "desc" amount [--date ...]
        try:
            tokens = shlex.split(remainder)
        except ValueError as e:
            console.print(f"[red]Parse error: {e}[/red]")
            return

        if len(tokens) < 2:
            console.print("[red]Usage: reimburse 500 :: Flight  or  reimburse \"Flight\" 500 [--date YYYY-MM-DD][/red]")
            return

        description = tokens[0]
        try:
            amt = Decimal(tokens[1])
        except InvalidOperation:
            console.print(f"[red]Invalid amount: {tokens[1]}[/red]")
            return

        r_date = date.today()
        for i, tok in enumerate(tokens[2:], start=2):
            if tok in ("--date", "-d") and i + 1 < len(tokens):
                try:
                    r_date = date.fromisoformat(tokens[i + 1])
                except ValueError:
                    console.print(f"[red]Invalid date: {tokens[i + 1]}. Use YYYY-MM-DD.[/red]")
                    return
                break

    r = Reimbursement(
        project_id=proj.id,
        date=r_date,
        description=description,
        amount=amt,
    )
    db.save_reimbursement(conn, r)
    console.print(f"[green]Reimbursement added:[/green] {description} — ${amt:,.2f} on {_fmtdate(r_date)}")


def _handle_clear(conn, proj, period_arg):
    """Clear entries for a period with confirmation."""
    if proj.project_type == "simple":
        try:
            ref_date = _parse_month_arg(period_arg)
        except SystemExit:
            return
        ms = get_month_start(ref_date)
        month_label = ms.strftime("%B %Y")
        if not click.confirm(f"Clear all entries for {month_label} on '{proj.name}'?", default=False):
            console.print("[dim]Cancelled.[/dim]")
            return
        deleted = db.delete_simple_entries_for_month(conn, proj.id, ms)
        console.print(f"[green]Cleared {deleted} entries for {month_label}.[/green]")
    else:
        try:
            ref_date = _parse_week_arg(period_arg)
        except SystemExit:
            return
        ws = get_week_start(ref_date)
        if not click.confirm(f"Clear all entries for week of {_fmtdate(ws)} on '{proj.name}'?", default=False):
            console.print("[dim]Cancelled.[/dim]")
            return
        deleted = db.delete_time_entries_for_week(conn, proj.id, ws)
        console.print(f"[green]Cleared {deleted} entries for week of {_fmtdate(ws)}.[/green]")


def _handle_setup(conn):
    """Run payee info setup within the session."""
    existing = db.get_payee_info(conn)

    def prompt_with_default(label, default=""):
        val = click.prompt(label, default=default, show_default=bool(default))
        return val

    console.print("[bold]Payee Info Setup[/bold]")
    info = PayeeInfo(
        name=prompt_with_default("Name", existing.name if existing else ""),
        address_line1=prompt_with_default("Address line 1", existing.address_line1 if existing else ""),
        address_line2=prompt_with_default("Address line 2 (city, state, zip)", existing.address_line2 if existing else ""),
        phone=prompt_with_default("Phone", existing.phone if existing else ""),
        email=prompt_with_default("Email", existing.email if existing else ""),
    )
    db.save_payee_info(conn, info)
    console.print("[green]Payee info saved.[/green]")


def _handle_project_command(conn, proj, text, period_start, ref_date):
    """Handle project subcommands. Returns (proj, period_start, ref_date) or None if unchanged."""
    parts = text.split(None, 2)
    subcmd = parts[1] if len(parts) > 1 else ""
    arg = parts[2] if len(parts) > 2 else ""

    if subcmd in ("list", "use"):
        if arg:
            new_proj = db.get_project_by_name(conn, arg.strip())
            if not new_proj:
                console.print(f"[red]Project '{arg.strip()}' not found.[/red]")
                return None
            if not new_proj.active:
                console.print(f"[yellow]'{new_proj.name}' is closed. Reopen it first with 'project open \"{new_proj.name}\"'[/yellow]")
                return None
        else:
            new_proj = _select_project_interactive(conn)
            if not new_proj:
                return None

        db.set_current_project(conn, new_proj.id)
        console.print(f"[green]Selected project: '{new_proj.name}'[/green]")

        # Recalculate period start for new project type
        if new_proj.project_type == "simple":
            new_period_start = get_month_start(date.today())
        else:
            new_period_start = get_week_start(date.today())
        return (new_proj, new_period_start, date.today())

    elif subcmd == "new":
        try:
            project_new.callback()
        except SystemExit:
            pass
        # Reload current project from DB
        new_proj = db.get_current_project(conn)
        if new_proj:
            if new_proj.project_type == "simple":
                new_period_start = get_month_start(date.today())
            else:
                new_period_start = get_week_start(date.today())
            return (new_proj, new_period_start, date.today())
        return None

    elif subcmd == "close":
        if arg:
            target = db.get_project_by_name(conn, arg.strip())
            if not target:
                console.print(f"[red]Project '{arg.strip()}' not found.[/red]")
                return None
        else:
            target = _select_project_interactive(conn)
            if not target:
                return None
        db.close_project(conn, target.id)
        console.print(f"[green]Project '{target.name}' closed.[/green]")
        # If we closed the current project, prompt for a new one
        if proj and target.id == proj.id:
            console.print("[yellow]Current project was closed. Select a new one:[/yellow]")
            new_proj = _select_project_interactive(conn)
            if new_proj:
                db.set_current_project(conn, new_proj.id)
                if new_proj.project_type == "simple":
                    new_period_start = get_month_start(date.today())
                else:
                    new_period_start = get_week_start(date.today())
                return (new_proj, new_period_start, date.today())
        return None

    elif subcmd == "open":
        if arg:
            target = db.get_project_by_name(conn, arg.strip())
            if not target:
                console.print(f"[red]Project '{arg.strip()}' not found.[/red]")
                return None
        else:
            target = _select_project_interactive(conn, closed=True)
            if not target:
                return None
        db.reopen_project(conn, target.id)
        console.print(f"[green]Project '{target.name}' reopened.[/green]")
        return None

    else:
        console.print("[red]Usage: project list|use|new|close|open[/red]")
        return None


def _dispatch_command(conn, proj, text, period_start, ref_date):
    """Route user input to the appropriate handler.

    Returns (proj, period_start, ref_date, should_show_view) tuple.
    """
    lower = text.lower().strip()
    show_view = False

    # 1. Exit
    if lower in ("done", "quit", "exit"):
        return None  # signal to exit

    # 2. Help
    if lower == "help":
        _show_help(proj)
        return (proj, period_start, ref_date, False)

    # 3. Period navigation: week
    if lower == "week" or lower.startswith("week "):
        arg = text.split(None, 1)[1].strip() if " " in text else None
        if proj.project_type == "simple" and arg:
            console.print("[yellow]This is a simple project — showing month view instead.[/yellow]")
        if proj.project_type != "simple":
            try:
                nav_date = _parse_week_arg(arg)
            except SystemExit:
                return (proj, period_start, ref_date, False)
            period_start = get_week_start(nav_date)
            ref_date = period_start
        else:
            # For simple projects, "week" shows current month
            pass
        return (proj, period_start, ref_date, True)

    # 4. Period navigation: month
    if lower == "month" or lower.startswith("month "):
        arg = text.split(None, 1)[1].strip() if " " in text else None
        if proj.project_type != "simple" and arg:
            console.print("[yellow]This is a weekly project — showing week view instead.[/yellow]")
        if proj.project_type == "simple":
            try:
                nav_date = _parse_month_arg(arg)
            except SystemExit:
                return (proj, period_start, ref_date, False)
            period_start = get_month_start(nav_date)
            ref_date = period_start
        else:
            # For weekly projects, "month" shows current week
            pass
        return (proj, period_start, ref_date, True)

    # 5. Project management
    if lower.startswith("project"):
        result = _handle_project_command(conn, proj, text, period_start, ref_date)
        if result:
            proj, period_start, ref_date = result
            return (proj, period_start, ref_date, True)
        return (proj, period_start, ref_date, False)

    # 6. Invoice
    if lower == "invoice" or lower.startswith("invoice "):
        arg = text.split(None, 1)[1].strip() if " " in text else None
        _handle_invoice(conn, proj, arg)
        return (proj, period_start, ref_date, False)

    # 7. Reimburse
    if lower.startswith("reimburse"):
        _handle_reimburse(conn, proj, text)
        return (proj, period_start, ref_date, True)

    # 8. Clear
    if lower == "clear" or lower.startswith("clear "):
        arg = text.split(None, 1)[1].strip() if " " in text else None
        _handle_clear(conn, proj, arg)
        return (proj, period_start, ref_date, True)

    # 9. Setup
    if lower == "setup":
        _handle_setup(conn)
        return (proj, period_start, ref_date, False)

    # 10. Fallback: treat as time entry
    if proj.project_type == "simple":
        _log_simple(conn, proj, text, ref_date)
    else:
        is_holiday = False
        entry_text = text
        if text.lower().startswith("holiday "):
            is_holiday = True
            entry_text = text[8:]
        _log_text(conn, proj, entry_text, ref_date, is_holiday, "")

    return (proj, period_start, ref_date, True)


def _interactive_session():
    """Main unified interactive session — entered when running `timetracker` with no args."""
    conn = db.get_connection()

    # Load or select current project
    proj = db.get_current_project(conn)
    if not proj:
        proj = _select_project_interactive(conn)
        if not proj:
            conn.close()
            return
        db.set_current_project(conn, proj.id)

    # Initialize period start
    if proj.project_type == "simple":
        period_start = get_month_start(date.today())
    else:
        period_start = get_week_start(date.today())
    ref_date = date.today()

    # Show initial view
    _show_current_view(conn, proj, period_start)

    # Main loop
    session = PromptSession()
    while True:
        try:
            text = session.prompt(HTML(f"<b><cyan>{proj.name}&gt; </cyan></b>")).strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break

        if not text:
            continue

        result = _dispatch_command(conn, proj, text, period_start, ref_date)

        if result is None:
            # Exit signal
            break

        proj, period_start, ref_date, show_view = result

        if show_view:
            _show_current_view(conn, proj, period_start)

    conn.close()


if __name__ == "__main__":
    cli()
