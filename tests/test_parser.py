"""Tests for the natural language time parser."""

from datetime import date, time
from timetracker.parser import parse_time_entry, parse_multi_day


def test_full_day_with_lunch_and_dinner():
    result, label = parse_time_entry("9am to 11pm, lunch at noon, dinner at 6")
    assert result.morning_call == time(9, 0)
    assert result.lunch == time(12, 0)
    assert result.afternoon_call == time(13, 0)  # lunch + 1hr
    assert result.dinner == time(18, 0)
    assert result.evening_call == time(19, 0)  # dinner + 1hr
    assert result.end_of_day == time(23, 0)
    assert label == ""


def test_day_with_lunch_only():
    result, _ = parse_time_entry("10am to 5pm, lunch at 1")
    assert result.morning_call == time(10, 0)
    assert result.lunch == time(13, 0)
    assert result.afternoon_call == time(14, 0)
    assert result.dinner is None
    assert result.evening_call is None
    assert result.end_of_day == time(17, 0)


def test_no_meals():
    result, _ = parse_time_entry("9am to 5pm")
    assert result.morning_call == time(9, 0)
    assert result.end_of_day == time(17, 0)
    assert result.lunch is None
    assert result.dinner is None


def test_evening_only():
    result, _ = parse_time_entry("6pm to 11pm")
    assert result.evening_call == time(18, 0)
    assert result.end_of_day == time(23, 0)
    assert result.morning_call is None


def test_day_off():
    result, _ = parse_time_entry("off")
    assert result.morning_call is None
    assert result.end_of_day is None


def test_day_off_phrase():
    result, _ = parse_time_entry("day off")
    assert result.morning_call is None


def test_lunch_at_noon():
    result, _ = parse_time_entry("9am to 7pm, lunch at noon")
    assert result.lunch == time(12, 0)
    assert result.afternoon_call == time(13, 0)


def test_explicit_pm_times():
    result, _ = parse_time_entry("10am to 10pm, lunch at 1pm, dinner at 6pm")
    assert result.morning_call == time(10, 0)
    assert result.lunch == time(13, 0)
    assert result.afternoon_call == time(14, 0)
    assert result.dinner == time(18, 0)
    assert result.evening_call == time(19, 0)
    assert result.end_of_day == time(22, 0)


def test_half_day_morning():
    result, _ = parse_time_entry("10am to 1pm")
    assert result.morning_call == time(10, 0)
    assert result.end_of_day == time(13, 0)


# --- Shorthand format ---

def test_shorthand_full_day():
    result, _ = parse_time_entry("10 to 10 // 12 to 1 // 5 to 6")
    assert result.morning_call == time(10, 0)
    assert result.lunch == time(12, 0)
    assert result.afternoon_call == time(13, 0)
    assert result.dinner == time(17, 0)
    assert result.evening_call == time(18, 0)
    assert result.end_of_day == time(22, 0)


def test_shorthand_no_dinner():
    result, _ = parse_time_entry("8 to 5 // 12 to 1")
    assert result.morning_call == time(8, 0)
    assert result.lunch == time(12, 0)
    assert result.afternoon_call == time(13, 0)
    assert result.dinner is None
    assert result.end_of_day == time(17, 0)


def test_shorthand_no_lunch_with_dinner():
    result, _ = parse_time_entry("1pm to 10 // // 5 to 6")
    assert result.morning_call is None
    assert result.afternoon_call == time(13, 0)
    assert result.dinner == time(17, 0)
    assert result.evening_call == time(18, 0)
    assert result.end_of_day == time(22, 0)


def test_shorthand_afternoon_two_segments():
    """With afternoon start and 2 segments, segment 2 is dinner not lunch."""
    result, _ = parse_time_entry("1 to 10 // 5 to 6")
    assert result.morning_call is None
    assert result.lunch is None
    assert result.afternoon_call == time(13, 0)
    assert result.dinner == time(17, 0)
    assert result.evening_call == time(18, 0)
    assert result.end_of_day == time(22, 0)


def test_shorthand_no_meals():
    result, _ = parse_time_entry("9 to 5")
    # No // so falls through to normal parser
    assert result.morning_call == time(9, 0)
    assert result.end_of_day == time(17, 0)


# --- "lunch from X to Y" syntax ---

def test_lunch_from_to():
    result, _ = parse_time_entry("8am to 5pm with lunch from 1 to 2")
    assert result.morning_call == time(8, 0)
    assert result.lunch == time(13, 0)
    assert result.afternoon_call == time(14, 0)
    assert result.end_of_day == time(17, 0)


def test_lunch_and_dinner_from_to():
    result, _ = parse_time_entry("9am to 11pm, lunch from noon to 1pm, dinner from 6 to 7")
    assert result.morning_call == time(9, 0)
    assert result.lunch == time(12, 0)
    assert result.afternoon_call == time(13, 0)
    assert result.dinner == time(18, 0)
    assert result.evening_call == time(19, 0)
    assert result.end_of_day == time(23, 0)


# --- Labels ---

def test_label_extraction():
    result, label = parse_time_entry("9am to 5pm :: Rehearsal")
    assert result.morning_call == time(9, 0)
    assert result.end_of_day == time(17, 0)
    assert label == "Rehearsal"


def test_label_with_shorthand():
    result, label = parse_time_entry("10 to 10 // 12 to 1 // 5 to 6 :: Tech")
    assert result.morning_call == time(10, 0)
    assert result.end_of_day == time(22, 0)
    assert label == "Tech"


def test_no_label():
    result, label = parse_time_entry("9am to 5pm")
    assert label == ""


def test_label_in_multi_day():
    ref = date(2026, 3, 4)  # a Wednesday
    entries = parse_multi_day("wed 9am to 5pm :: Rehearsal", ref)
    assert len(entries) == 1
    assert entries[0].label == "Rehearsal"
    assert entries[0].times.morning_call == time(9, 0)


def test_label_single_day_no_day_ref():
    ref = date(2026, 3, 4)
    entries = parse_multi_day("9am to 5pm :: Preview", ref)
    assert len(entries) == 1
    assert entries[0].label == "Preview"


# --- Multi-day parsing ---

def test_multi_day_off_and_work():
    # Wednesday = 2026-02-25 in the week of 2026-03-01 (Sun)
    ref = date(2026, 3, 1)  # a Sunday
    entries = parse_multi_day(
        "on monday and tuesday I didn't work. On Wednesday, I worked 8am to 5pm with lunch from 1 to 2",
        ref,
    )
    assert len(entries) == 3

    # Monday and Tuesday are off
    mon = [e for e in entries if e.date == date(2026, 2, 23)][0]
    tue = [e for e in entries if e.date == date(2026, 2, 24)][0]
    assert mon.is_off
    assert tue.is_off

    # Wednesday has work
    wed = [e for e in entries if e.date == date(2026, 2, 25)][0]
    assert not wed.is_off
    assert wed.times.morning_call == time(8, 0)
    assert wed.times.lunch == time(13, 0)
    assert wed.times.afternoon_call == time(14, 0)
    assert wed.times.end_of_day == time(17, 0)


def test_multi_day_resolves_to_current_week():
    ref = date(2026, 3, 4)  # a Wednesday
    entries = parse_multi_day("friday 9am to 5pm", ref)
    assert len(entries) == 1
    assert entries[0].date == date(2026, 3, 6)  # Friday of that week


def test_same_as_day():
    """'same as monday' should set copy_from to Monday's date."""
    ref = date(2026, 3, 3)  # a Tuesday
    entries = parse_multi_day("on tuesday I worked the same as monday", ref)
    assert len(entries) == 1
    assert entries[0].date == date(2026, 3, 3)  # Tuesday
    assert entries[0].copy_from == date(2026, 3, 2)  # Monday


def test_single_day_no_day_reference():
    """No day-of-week reference falls back to ref_date."""
    ref = date(2026, 3, 1)
    entries = parse_multi_day("9am to 5pm, lunch at noon", ref)
    assert len(entries) == 1
    assert entries[0].date == ref
    assert entries[0].times.morning_call == time(9, 0)
