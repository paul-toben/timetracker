import sqlite3
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from typing import Optional

from .models import PayeeInfo, Project, Reimbursement, SimpleEntry, TimeEntry

DB_DIR = Path.home() / ".timetracker"
DB_PATH = DB_DIR / "timetracker.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS payee_info (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL DEFAULT '',
    address_line1 TEXT NOT NULL DEFAULT '',
    address_line2 TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    project_type TEXT NOT NULL DEFAULT 'weekly',
    attention TEXT NOT NULL DEFAULT '',
    company_name TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    city_state_zip TEXT NOT NULL DEFAULT '',
    day_rate_minimum_hours TEXT NOT NULL DEFAULT '10',
    base_day_rate TEXT NOT NULL DEFAULT '0',
    ot_rate TEXT NOT NULL DEFAULT '0',
    seventh_day_rate TEXT NOT NULL DEFAULT '0',
    seventh_day_hourly TEXT NOT NULL DEFAULT '0',
    per_diem TEXT NOT NULL DEFAULT '0',
    kit_fee TEXT NOT NULL DEFAULT '0',
    meal_penalty_amount TEXT NOT NULL DEFAULT '25',
    hourly_rate TEXT NOT NULL DEFAULT '0',
    active INTEGER NOT NULL DEFAULT 1,
    current INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS time_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    date TEXT NOT NULL,
    morning_call TEXT,
    lunch TEXT,
    afternoon_call TEXT,
    dinner TEXT,
    evening_call TEXT,
    end_of_day TEXT,
    is_holiday INTEGER NOT NULL DEFAULT 0,
    label TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE(project_id, date)
);

CREATE TABLE IF NOT EXISTS reimbursements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    date TEXT NOT NULL,
    description TEXT NOT NULL,
    amount TEXT NOT NULL DEFAULT '0'
);

CREATE TABLE IF NOT EXISTS simple_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    date TEXT NOT NULL,
    hours TEXT NOT NULL DEFAULT '0',
    label TEXT NOT NULL DEFAULT '',
    cost TEXT NOT NULL DEFAULT '0',
    UNIQUE(project_id, date, label)
);
"""


def _time_to_str(t: Optional[time]) -> Optional[str]:
    if t is None:
        return None
    return t.strftime("%H:%M")


def _str_to_time(s: Optional[str]) -> Optional[time]:
    if s is None:
        return None
    parts = s.split(":")
    return time(int(parts[0]), int(parts[1]))


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns and tables that may be missing from older databases."""
    cursor = conn.execute("PRAGMA table_info(projects)")
    columns = {row[1] for row in cursor.fetchall()}
    if "meal_penalty_amount" not in columns:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN meal_penalty_amount TEXT NOT NULL DEFAULT '25'"
        )
    if "project_type" not in columns:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN project_type TEXT NOT NULL DEFAULT 'weekly'"
        )
    if "company_name" not in columns:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN company_name TEXT NOT NULL DEFAULT ''"
        )
    if "hourly_rate" not in columns:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN hourly_rate TEXT NOT NULL DEFAULT '0'"
        )
    if "current" not in columns:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN current INTEGER NOT NULL DEFAULT 0"
        )
        # Migrate: the old 'active' flag meant 'current', so copy it over
        conn.execute("UPDATE projects SET current = active")
        # All existing projects should be active (open), set active=1
        conn.execute("UPDATE projects SET active = 1")
    conn.commit()

    cursor = conn.execute("PRAGMA table_info(time_entries)")
    te_columns = {row[1] for row in cursor.fetchall()}
    if "label" not in te_columns:
        conn.execute(
            "ALTER TABLE time_entries ADD COLUMN label TEXT NOT NULL DEFAULT ''"
        )
        conn.commit()

    # Create simple_entries table if missing (older DBs)
    conn.execute("""CREATE TABLE IF NOT EXISTS simple_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL REFERENCES projects(id),
        date TEXT NOT NULL,
        hours TEXT NOT NULL DEFAULT '0',
        label TEXT NOT NULL DEFAULT '',
        cost TEXT NOT NULL DEFAULT '0',
        UNIQUE(project_id, date, label)
    )""")
    conn.commit()


def get_connection() -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


# --- Payee Info ---

def get_payee_info(conn: sqlite3.Connection) -> Optional[PayeeInfo]:
    row = conn.execute("SELECT * FROM payee_info WHERE id = 1").fetchone()
    if row is None:
        return None
    return PayeeInfo(
        name=row["name"],
        address_line1=row["address_line1"],
        address_line2=row["address_line2"],
        phone=row["phone"],
        email=row["email"],
    )


def save_payee_info(conn: sqlite3.Connection, info: PayeeInfo) -> None:
    conn.execute(
        """INSERT INTO payee_info (id, name, address_line1, address_line2, phone, email)
           VALUES (1, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
               name=excluded.name, address_line1=excluded.address_line1,
               address_line2=excluded.address_line2, phone=excluded.phone,
               email=excluded.email""",
        (info.name, info.address_line1, info.address_line2, info.phone, info.email),
    )
    conn.commit()


# --- Projects ---

def create_project(conn: sqlite3.Connection, project: Project) -> int:
    cur = conn.execute(
        """INSERT INTO projects (name, project_type, attention, company_name,
           address, city_state_zip,
           day_rate_minimum_hours, base_day_rate, ot_rate, seventh_day_rate,
           seventh_day_hourly, per_diem, kit_fee, meal_penalty_amount,
           hourly_rate, active, current)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            project.name, project.project_type, project.attention,
            project.company_name, project.address,
            project.city_state_zip, str(project.day_rate_minimum_hours),
            str(project.base_day_rate), str(project.ot_rate),
            str(project.seventh_day_rate), str(project.seventh_day_hourly),
            str(project.per_diem), str(project.kit_fee),
            str(project.meal_penalty_amount), str(project.hourly_rate),
            1 if project.active else 0,
            1 if project.current else 0,
        ),
    )
    conn.commit()
    return cur.lastrowid


def _row_to_project(row: sqlite3.Row) -> Project:
    return Project(
        id=row["id"],
        name=row["name"],
        project_type=row["project_type"],
        attention=row["attention"],
        company_name=row["company_name"],
        address=row["address"],
        city_state_zip=row["city_state_zip"],
        day_rate_minimum_hours=Decimal(row["day_rate_minimum_hours"]),
        base_day_rate=Decimal(row["base_day_rate"]),
        ot_rate=Decimal(row["ot_rate"]),
        seventh_day_rate=Decimal(row["seventh_day_rate"]),
        seventh_day_hourly=Decimal(row["seventh_day_hourly"]),
        per_diem=Decimal(row["per_diem"]),
        kit_fee=Decimal(row["kit_fee"]),
        meal_penalty_amount=Decimal(row["meal_penalty_amount"]),
        hourly_rate=Decimal(row["hourly_rate"]),
        active=bool(row["active"]),
        current=bool(row["current"]),
    )


def get_all_projects(conn: sqlite3.Connection) -> list[Project]:
    rows = conn.execute("SELECT * FROM projects ORDER BY name").fetchall()
    return [_row_to_project(r) for r in rows]


def get_active_projects(conn: sqlite3.Connection) -> list[Project]:
    """Get all open/active (non-closed) projects."""
    rows = conn.execute(
        "SELECT * FROM projects WHERE active = 1 ORDER BY name"
    ).fetchall()
    return [_row_to_project(r) for r in rows]


def get_current_project(conn: sqlite3.Connection) -> Optional[Project]:
    """Get the currently selected project."""
    row = conn.execute("SELECT * FROM projects WHERE current = 1").fetchone()
    if row is None:
        return None
    return _row_to_project(row)


# Keep old name as alias for compatibility
get_active_project = get_current_project


def get_project_by_name(conn: sqlite3.Connection, name: str) -> Optional[Project]:
    row = conn.execute(
        "SELECT * FROM projects WHERE LOWER(name) = LOWER(?)", (name,)
    ).fetchone()
    if row is None:
        return None
    return _row_to_project(row)


def set_current_project(conn: sqlite3.Connection, project_id: int) -> None:
    """Set a project as the current (selected) one. Only one can be current."""
    conn.execute("UPDATE projects SET current = 0")
    conn.execute("UPDATE projects SET current = 1 WHERE id = ?", (project_id,))
    conn.commit()


# Keep old name as alias for compatibility
set_active_project = set_current_project


def close_project(conn: sqlite3.Connection, project_id: int) -> None:
    """Close/archive a project. Also unsets current if it was current."""
    conn.execute("UPDATE projects SET active = 0, current = 0 WHERE id = ?", (project_id,))
    conn.commit()


def reopen_project(conn: sqlite3.Connection, project_id: int) -> None:
    """Reopen a closed project."""
    conn.execute("UPDATE projects SET active = 1 WHERE id = ?", (project_id,))
    conn.commit()


# --- Time Entries ---

def save_time_entry(conn: sqlite3.Connection, entry: TimeEntry) -> int:
    cur = conn.execute(
        """INSERT INTO time_entries (project_id, date, morning_call, lunch,
           afternoon_call, dinner, evening_call, end_of_day, is_holiday, label, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(project_id, date) DO UPDATE SET
               morning_call=excluded.morning_call, lunch=excluded.lunch,
               afternoon_call=excluded.afternoon_call, dinner=excluded.dinner,
               evening_call=excluded.evening_call, end_of_day=excluded.end_of_day,
               is_holiday=excluded.is_holiday, label=excluded.label, notes=excluded.notes""",
        (
            entry.project_id, entry.date.isoformat(),
            _time_to_str(entry.morning_call), _time_to_str(entry.lunch),
            _time_to_str(entry.afternoon_call), _time_to_str(entry.dinner),
            _time_to_str(entry.evening_call), _time_to_str(entry.end_of_day),
            1 if entry.is_holiday else 0, entry.label, entry.notes,
        ),
    )
    conn.commit()
    return cur.lastrowid


def get_time_entries_for_week(
    conn: sqlite3.Connection, project_id: int, week_start: date
) -> list[TimeEntry]:
    """Get time entries for a Mon-Sun week starting at week_start."""
    from datetime import timedelta
    week_end = week_start + timedelta(days=6)
    rows = conn.execute(
        """SELECT * FROM time_entries
           WHERE project_id = ? AND date BETWEEN ? AND ?
           ORDER BY date""",
        (project_id, week_start.isoformat(), week_end.isoformat()),
    ).fetchall()
    return [_row_to_entry(r) for r in rows]


def delete_time_entries_for_week(
    conn: sqlite3.Connection, project_id: int, week_start: date
) -> int:
    """Delete all time entries for a Mon-Sun week. Returns number of rows deleted."""
    from datetime import timedelta
    week_end = week_start + timedelta(days=6)
    cur = conn.execute(
        "DELETE FROM time_entries WHERE project_id = ? AND date BETWEEN ? AND ?",
        (project_id, week_start.isoformat(), week_end.isoformat()),
    )
    conn.commit()
    return cur.rowcount


def delete_time_entry(conn: sqlite3.Connection, project_id: int, entry_date: date) -> int:
    """Delete a single day's time entry. Returns number of rows deleted."""
    cur = conn.execute(
        "DELETE FROM time_entries WHERE project_id = ? AND date = ?",
        (project_id, entry_date.isoformat()),
    )
    conn.commit()
    return cur.rowcount


def get_time_entry(conn: sqlite3.Connection, project_id: int, entry_date: date) -> Optional[TimeEntry]:
    """Get a single day's time entry."""
    row = conn.execute(
        "SELECT * FROM time_entries WHERE project_id = ? AND date = ?",
        (project_id, entry_date.isoformat()),
    ).fetchone()
    if row is None:
        return None
    return _row_to_entry(row)


def _row_to_entry(row: sqlite3.Row) -> TimeEntry:
    return TimeEntry(
        id=row["id"],
        project_id=row["project_id"],
        date=date.fromisoformat(row["date"]),
        morning_call=_str_to_time(row["morning_call"]),
        lunch=_str_to_time(row["lunch"]),
        afternoon_call=_str_to_time(row["afternoon_call"]),
        dinner=_str_to_time(row["dinner"]),
        evening_call=_str_to_time(row["evening_call"]),
        end_of_day=_str_to_time(row["end_of_day"]),
        is_holiday=bool(row["is_holiday"]),
        label=row["label"],
        notes=row["notes"],
    )


# --- Reimbursements ---

def save_reimbursement(conn: sqlite3.Connection, r: Reimbursement) -> int:
    cur = conn.execute(
        """INSERT INTO reimbursements (project_id, date, description, amount)
           VALUES (?, ?, ?, ?)""",
        (r.project_id, r.date.isoformat(), r.description, str(r.amount)),
    )
    conn.commit()
    return cur.lastrowid


def get_reimbursements_for_week(
    conn: sqlite3.Connection, project_id: int, week_start: date
) -> list[Reimbursement]:
    from datetime import timedelta
    week_end = week_start + timedelta(days=6)
    return _get_reimbursements_between(conn, project_id, week_start, week_end)


def get_reimbursements_for_month(
    conn: sqlite3.Connection, project_id: int, month_start: date
) -> list[Reimbursement]:
    """Get reimbursements for a calendar month."""
    import calendar
    last_day = calendar.monthrange(month_start.year, month_start.month)[1]
    month_end = month_start.replace(day=last_day)
    return _get_reimbursements_between(conn, project_id, month_start, month_end)


def _get_reimbursements_between(
    conn: sqlite3.Connection, project_id: int, start: date, end: date
) -> list[Reimbursement]:
    rows = conn.execute(
        """SELECT * FROM reimbursements
           WHERE project_id = ? AND date BETWEEN ? AND ?
           ORDER BY date""",
        (project_id, start.isoformat(), end.isoformat()),
    ).fetchall()
    return [
        Reimbursement(
            id=row["id"],
            project_id=row["project_id"],
            date=date.fromisoformat(row["date"]),
            description=row["description"],
            amount=Decimal(row["amount"]),
        )
        for row in rows
    ]


# --- Simple Entries ---

def save_simple_entry(conn: sqlite3.Connection, entry: SimpleEntry) -> int:
    cur = conn.execute(
        """INSERT INTO simple_entries (project_id, date, hours, label, cost)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(project_id, date, label) DO UPDATE SET
               hours=excluded.hours, cost=excluded.cost""",
        (
            entry.project_id, entry.date.isoformat(),
            str(entry.hours), entry.label, str(entry.cost),
        ),
    )
    conn.commit()
    return cur.lastrowid


def get_simple_entries_for_month(
    conn: sqlite3.Connection, project_id: int, month_start: date
) -> list[SimpleEntry]:
    import calendar
    last_day = calendar.monthrange(month_start.year, month_start.month)[1]
    month_end = month_start.replace(day=last_day)
    rows = conn.execute(
        """SELECT * FROM simple_entries
           WHERE project_id = ? AND date BETWEEN ? AND ?
           ORDER BY date, label""",
        (project_id, month_start.isoformat(), month_end.isoformat()),
    ).fetchall()
    return [_row_to_simple_entry(r) for r in rows]


def delete_simple_entry(
    conn: sqlite3.Connection, project_id: int, entry_date: date, label: str
) -> int:
    cur = conn.execute(
        "DELETE FROM simple_entries WHERE project_id = ? AND date = ? AND label = ?",
        (project_id, entry_date.isoformat(), label),
    )
    conn.commit()
    return cur.rowcount


def delete_simple_entries_for_date(
    conn: sqlite3.Connection, project_id: int, entry_date: date
) -> int:
    """Delete all simple entries for a specific date."""
    cur = conn.execute(
        "DELETE FROM simple_entries WHERE project_id = ? AND date = ?",
        (project_id, entry_date.isoformat()),
    )
    conn.commit()
    return cur.rowcount


def delete_simple_entries_for_month(
    conn: sqlite3.Connection, project_id: int, month_start: date
) -> int:
    import calendar
    last_day = calendar.monthrange(month_start.year, month_start.month)[1]
    month_end = month_start.replace(day=last_day)
    cur = conn.execute(
        "DELETE FROM simple_entries WHERE project_id = ? AND date BETWEEN ? AND ?",
        (project_id, month_start.isoformat(), month_end.isoformat()),
    )
    conn.commit()
    return cur.rowcount


def _row_to_simple_entry(row: sqlite3.Row) -> SimpleEntry:
    return SimpleEntry(
        id=row["id"],
        project_id=row["project_id"],
        date=date.fromisoformat(row["date"]),
        hours=Decimal(row["hours"]),
        label=row["label"],
        cost=Decimal(row["cost"]),
    )
