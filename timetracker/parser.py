"""Natural language time entry parser.

Parses strings like:
    "9am to 11pm, lunch at noon, dinner at 6"
    "10am to 5pm, lunch at 1"
    "on Wednesday I worked 8am to 5pm with lunch from 1 to 2"
    "monday and tuesday off. wednesday 9am to 6pm, lunch at noon"

Into structured time fields: morning_call, lunch, afternoon_call, dinner, evening_call, end_of_day.
Supports multi-day input with day-of-week references.
"""

import re
from datetime import date, time, timedelta
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional


def _extract_label(text: str) -> tuple[str, str]:
    """Extract a :: label from the end of text.

    Returns (text_without_label, label).
    "9am to 5pm :: Rehearsal" -> ("9am to 5pm", "Rehearsal")
    "9am to 5pm" -> ("9am to 5pm", "")
    """
    if '::' in text:
        parts = text.split('::', 1)
        return parts[0].strip(), parts[1].strip()
    return text, ""


_MONTH_NAMES = {
    'january': 1, 'jan': 1, 'february': 2, 'feb': 2,
    'march': 3, 'mar': 3, 'april': 4, 'apr': 4,
    'may': 5, 'june': 6, 'jun': 6,
    'july': 7, 'jul': 7, 'august': 8, 'aug': 8,
    'september': 9, 'sep': 9, 'sept': 9,
    'october': 10, 'oct': 10, 'november': 11, 'nov': 11,
    'december': 12, 'dec': 12,
}

_MONTH_RE = re.compile(
    r'(?:on\s+)?(' + '|'.join(_MONTH_NAMES.keys()) + r')\s+(\d{1,2})(?:\s*,?\s*)',
    re.IGNORECASE,
)


@dataclass
class ParsedSimpleEntry:
    hours: Decimal = Decimal("0")
    label: str = ""
    entry_date: Optional[date] = None  # extracted date, if any
    is_delete: bool = False  # "march 3 clear" or "march 3 delete :: Label"


def parse_simple_entry(text: str, ref_date: Optional[date] = None) -> ParsedSimpleEntry:
    """Parse '8 hours :: Onsite' or 'march 3 4.5 hrs :: Drafting'.

    Supports optional date prefixes:
        - Day names: 'mon 8 hours :: Onsite'
        - Month + day: 'march 3 8 hours :: Onsite'
        - 'on' prefix: 'on march 3, 8 hours :: Onsite'
        - YYYY-MM-DD: '2026-03-03 8 hours :: Onsite'

    Returns ParsedSimpleEntry with hours, label, and optional entry_date.
    """
    from datetime import timedelta as _td

    if ref_date is None:
        ref_date = date.today()

    text, label = _extract_label(text)
    text = text.strip()
    entry_date = None

    # Try YYYY-MM-DD prefix
    iso_match = re.match(r'(\d{4}-\d{2}-\d{2})\s+', text)
    if iso_match:
        try:
            entry_date = date.fromisoformat(iso_match.group(1))
            text = text[iso_match.end():].strip()
        except ValueError:
            pass

    # Try "on <month> <day>" or "<month> <day>" prefix
    if entry_date is None:
        month_match = _MONTH_RE.match(text)
        if month_match:
            month_name = month_match.group(1).lower()
            day_num = int(month_match.group(2))
            month_num = _MONTH_NAMES[month_name]
            # Use ref_date's year, but if the month is far in the past, use next year
            year = ref_date.year
            try:
                entry_date = date(year, month_num, day_num)
            except ValueError:
                pass
            else:
                text = text[month_match.end():].strip()

    # Try day-of-week prefix: "on monday" or "mon"
    if entry_date is None:
        day_prefix = re.match(
            r'(?:on\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday'
            r'|mon|tue|tues|wed|thu|thurs|fri|sat|sun)\s*,?\s+',
            text, re.IGNORECASE,
        )
        if day_prefix:
            day_name = day_prefix.group(1).lower()
            if day_name in _DAY_NAMES:
                entry_date = _resolve_day_of_week(day_name, ref_date)
                text = text[day_prefix.end():].strip()

    # Strip leading connectors left over
    text = re.sub(r'^(?:I\s+)?(?:worked\s+)?', '', text, flags=re.IGNORECASE).strip()

    # Check for clear/delete
    if re.match(r'(?:clear|delete|remove)\b', text, re.IGNORECASE):
        return ParsedSimpleEntry(label=label, entry_date=entry_date, is_delete=True)

    m = re.match(r'(\d+\.?\d*)\s*(?:hours?|hrs?)', text.strip(), re.IGNORECASE)
    if m:
        return ParsedSimpleEntry(hours=Decimal(m.group(1)), label=label, entry_date=entry_date)
    return ParsedSimpleEntry(label=label, entry_date=entry_date)


@dataclass
class ParsedTimes:
    morning_call: Optional[time] = None
    lunch: Optional[time] = None
    afternoon_call: Optional[time] = None
    dinner: Optional[time] = None
    evening_call: Optional[time] = None
    end_of_day: Optional[time] = None


@dataclass
class DayEntry:
    """A parsed entry for a single day."""
    date: date
    times: ParsedTimes
    is_off: bool = False
    copy_from: Optional[date] = None  # if set, copy entry from this date
    label: str = ""


_DAY_NAMES = {
    'monday': 0, 'mon': 0,
    'tuesday': 1, 'tue': 1, 'tues': 1,
    'wednesday': 2, 'wed': 2,
    'thursday': 3, 'thu': 3, 'thurs': 3,
    'friday': 4, 'fri': 4,
    'saturday': 5, 'sat': 5,
    'sunday': 6, 'sun': 6,
}

# Matches day names, including "and" lists like "monday and tuesday"
_DAY_LIST_RE = re.compile(
    r'(?:on\s+)?'
    r'((?:(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday'
    r'|mon|tue|tues|wed|thu|thurs|fri|sat|sun)'
    r'(?:\s*(?:,|and)\s*)?)+)',
    re.IGNORECASE,
)

_SINGLE_DAY_RE = re.compile(
    r'(monday|tuesday|wednesday|thursday|friday|saturday|sunday'
    r'|mon|tue|tues|wed|thu|thurs|fri|sat|sun)',
    re.IGNORECASE,
)


def _parse_single_time(s: str) -> Optional[time]:
    """Parse a single time string like '9am', '11:30pm', 'noon', '6'."""
    s = s.strip().lower()
    if s == 'noon':
        return time(12, 0)
    if s == 'midnight':
        return time(0, 0)

    m = re.fullmatch(r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)?', s, re.IGNORECASE)
    if not m:
        return None

    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ampm = m.group(3)

    if ampm:
        ampm = ampm.lower()
        if ampm == 'pm' and hour != 12:
            hour += 12
        elif ampm == 'am' and hour == 12:
            hour = 0
    # No am/pm: assume based on value
    # Hours 1-6 without am/pm are assumed PM (common in theater context)
    elif hour <= 6:
        hour += 12

    if hour > 23:
        hour = 23
    return time(hour, minute)


_TIME_PAT = r'(\d{1,2}(?::\d{2})?\s*(?:am|pm)?|noon|midnight)'


def _find_meal_time(text: str, keyword: str) -> tuple[Optional[time], Optional[time]]:
    """Find meal start and optional end time for 'lunch from 1 to 2' or 'lunch at 1'.

    Returns (meal_start, return_time). return_time is the time work resumes:
    - "lunch from 1 to 2" -> (1pm, 2pm)
    - "lunch at 1" -> (1pm, 1pm + 1hr)
    """
    # Try "keyword from X to Y" first
    from_to = re.compile(
        rf'{keyword}\s+from\s+{_TIME_PAT}\s+to\s+{_TIME_PAT}',
        re.IGNORECASE,
    )
    m = from_to.search(text)
    if m:
        start = _parse_single_time(m.group(1))
        end = _parse_single_time(m.group(2))
        # If end is before start, it's likely a PM time (e.g., "6 to 7" = 6pm to 7pm)
        if start and end and end < start:
            end = time(end.hour + 12, end.minute) if end.hour < 12 else end
        return (start, end)

    # Try "keyword at X"
    at_pat = re.compile(
        rf'{keyword}\s+(?:at\s+)?{_TIME_PAT}',
        re.IGNORECASE,
    )
    m = at_pat.search(text)
    if m:
        start = _parse_single_time(m.group(1))
        if start:
            return (start, _add_hour(start))
        return (None, None)

    return (None, None)


def _add_hour(t: time) -> time:
    """Add one hour to a time, capping at 23:59."""
    h = t.hour + 1
    if h > 23:
        h = 23
    return time(h, t.minute)


def _is_off_text(text: str) -> bool:
    """Check if text indicates a day off."""
    t = text.strip().lower()
    # Check for explicit off phrases
    if t in ('off', 'day off', 'no work', '-', "didn't work", 'did not work'):
        return True
    # Check for patterns like "didn't work" or "off" within longer text
    if re.search(r"(?:didn't|did not|don't)\s+work", t):
        return True
    if re.search(r'\boff\b', t) and not re.search(r'\d', t):
        return True
    return False


def _parse_shorthand(text: str) -> Optional[ParsedTimes]:
    """Parse shorthand format: '10 to 10 // 12 to 1 // 5 to 6'.

    Segments separated by //:
      1st = work start to end
      2nd = lunch start to end
      3rd = dinner start to end
    """
    if '//' not in text:
        return None

    segments = [s.strip() for s in text.split('//')]
    if not segments:
        return None

    result = ParsedTimes()

    # Parse work hours (first segment)
    to_pat = re.compile(rf'{_TIME_PAT}\s*(?:to|-)\s*{_TIME_PAT}', re.IGNORECASE)

    work_match = to_pat.search(segments[0])
    if not work_match:
        return None
    work_start = _parse_single_time(work_match.group(1))
    work_end = _parse_single_time(work_match.group(2))
    if not work_start or not work_end:
        return None

    # If end <= start, flip to PM (e.g. "10 to 10" = 10am to 10pm)
    if work_end <= work_start and work_end.hour < 12:
        work_end = time(work_end.hour + 12, work_end.minute)

    result.end_of_day = work_end

    # With 2 segments: if work starts in the afternoon, treat segment 2 as dinner
    # (since you wouldn't have lunch if you start at 1pm)
    # With 3 segments: segment 2 = lunch, segment 3 = dinner (as before)
    afternoon_start = work_start.hour >= 12
    treat_second_as_dinner = (len(segments) == 2 and afternoon_start)

    # Parse lunch (second segment, unless it's being treated as dinner)
    lunch_time = None
    afternoon_return = None
    if len(segments) >= 2 and segments[1] and not treat_second_as_dinner:
        lunch_match = to_pat.search(segments[1])
        if lunch_match:
            lunch_time = _parse_single_time(lunch_match.group(1))
            afternoon_return = _parse_single_time(lunch_match.group(2))
            if lunch_time and afternoon_return and afternoon_return < lunch_time:
                afternoon_return = time(afternoon_return.hour + 12, afternoon_return.minute) if afternoon_return.hour < 12 else afternoon_return

    # Parse dinner (third segment, or second segment if afternoon start with 2 segments)
    dinner_time = None
    evening_return = None
    dinner_segment = None
    if treat_second_as_dinner:
        dinner_segment = segments[1]
    elif len(segments) >= 3 and segments[2]:
        dinner_segment = segments[2]

    if dinner_segment:
        dinner_match = to_pat.search(dinner_segment)
        if dinner_match:
            dinner_time = _parse_single_time(dinner_match.group(1))
            evening_return = _parse_single_time(dinner_match.group(2))
            if dinner_time and evening_return and evening_return < dinner_time:
                evening_return = time(evening_return.hour + 12, evening_return.minute) if evening_return.hour < 12 else evening_return

    # Assign to slots using the same logic as natural language parser
    if lunch_time:
        result.morning_call = work_start
        result.lunch = lunch_time
        result.afternoon_call = afternoon_return
        if dinner_time:
            result.dinner = dinner_time
            result.evening_call = evening_return
    elif work_start.hour >= 17:
        result.evening_call = work_start
    elif work_start.hour >= 12:
        result.afternoon_call = work_start
        if dinner_time:
            result.dinner = dinner_time
            result.evening_call = evening_return
    else:
        if dinner_time:
            result.morning_call = work_start
            result.dinner = dinner_time
            result.evening_call = evening_return
        else:
            result.morning_call = work_start

    return result



def parse_time_entry(text: str) -> tuple[ParsedTimes, str]:
    """Parse a single-day natural language time entry string.

    Returns (ParsedTimes, label). Label is extracted from ':: label' suffix.

    Examples:
        "9am to 11pm, lunch at noon, dinner at 6"
        "10am to 5pm, lunch at 1"
        "8am to 5pm with lunch from 1 to 2"
        "9am to 11pm"
        "6pm to 11pm"  (evening only)
        "10 to 10 // 12 to 1 // 5 to 6"  (shorthand)
        "9am to 5pm :: Rehearsal"  (with label)
    """
    result = ParsedTimes()
    text, label = _extract_label(text)
    text_lower = text.lower().strip()

    # Try shorthand format first
    shorthand = _parse_shorthand(text_lower)
    if shorthand is not None:
        return shorthand, label

    # Check for day off
    if _is_off_text(text_lower):
        return result, label

    # Extract lunch and dinner times (supports "from X to Y" and "at X")
    lunch_time, afternoon_return = _find_meal_time(text, 'lunch')
    dinner_time, evening_return = _find_meal_time(text, 'dinner')

    # Extract start and end times from "X to Y" pattern
    # But skip meal "from X to Y" matches — find the work hours pattern
    to_pattern = re.compile(
        rf'{_TIME_PAT}\s+to\s+{_TIME_PAT}',
        re.IGNORECASE,
    )
    # Find all "X to Y" patterns
    work_start = None
    work_end = None
    for m in to_pattern.finditer(text):
        matched_text = text[:m.start()].lower().strip()
        # Skip if this match is preceded by "lunch from" or "dinner from"
        if matched_text.endswith(('lunch from', 'dinner from',
                                  'lunch', 'dinner')):
            continue
        work_start = _parse_single_time(m.group(1))
        work_end = _parse_single_time(m.group(2))
        break

    if work_start and work_end:
        result.end_of_day = work_end

        if lunch_time:
            # Has lunch — start is morning
            result.morning_call = work_start
            result.lunch = lunch_time
            result.afternoon_call = afternoon_return

            if dinner_time:
                result.dinner = dinner_time
                result.evening_call = evening_return
        elif work_start.hour >= 17:
            # Start at 5pm or later — evening only
            if dinner_time:
                result.evening_call = work_start
                # dinner during evening is unusual, but handle it
            else:
                result.evening_call = work_start
        elif work_start.hour >= 12:
            # Start at noon or later, no lunch — afternoon call
            result.afternoon_call = work_start
            if dinner_time:
                result.dinner = dinner_time
                result.evening_call = evening_return
        else:
            # Start before noon, no lunch
            if dinner_time:
                result.morning_call = work_start
                result.dinner = dinner_time
                result.evening_call = evening_return
            else:
                result.morning_call = work_start

    return result, label


def _resolve_day_of_week(day_name: str, ref_date: date) -> date:
    """Resolve a day-of-week name to a date in the week containing ref_date.

    Week is Monday-Sunday. ref_date determines which week we're in.
    """
    target_weekday = _DAY_NAMES[day_name.lower()]
    # Get Monday of the week containing ref_date
    monday = ref_date - timedelta(days=ref_date.weekday())
    return monday + timedelta(days=target_weekday)


def parse_multi_day(text: str, ref_date: date) -> list[DayEntry]:
    """Parse input that may reference multiple days of the week.

    Examples:
        "on monday and tuesday I didn't work. On Wednesday, I worked 8am to 5pm with lunch from 1 to 2"
        "monday off, tuesday off, wednesday 9am to 6pm lunch at noon"

    Returns a list of DayEntry objects, one per referenced day.
    If no day-of-week references are found, returns a single entry for ref_date.
    """
    # Check if the text contains any day-of-week references
    # Strip :: label for the day-name check only
    text_for_check = _extract_label(text)[0]
    if not _SINGLE_DAY_RE.search(text_for_check):
        # No day references — single entry for ref_date
        parsed, label = parse_time_entry(text)
        is_off = _is_off_text(text_for_check)
        return [DayEntry(date=ref_date, times=parsed, is_off=is_off, label=label)]

    # Split text into chunks by day references.
    # Strategy: find each day name mention and associate it with the text that follows
    # until the next day name mention.
    entries = []

    # Split on sentence boundaries and day-name boundaries
    # First, split on periods and semicolons
    chunks = re.split(r'[.;]\s*', text)

    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue

        # Check for "same as <day>" pattern first
        same_as = re.search(
            r'(?:same\s+(?:as|hours|schedule|times?)\s+(?:as\s+)?)'
            r'(monday|tuesday|wednesday|thursday|friday|saturday|sunday'
            r'|mon|tue|tues|wed|thu|thurs|fri|sat|sun)',
            chunk, re.IGNORECASE,
        )

        # Find the subject days — days being assigned to (not the "same as" reference)
        if same_as:
            ref_day_name = same_as.group(1).lower()
            copy_source = _resolve_day_of_week(ref_day_name, ref_date)
            # Subject days are all day names in the chunk EXCEPT the reference day
            subject_days = [
                m.group(1).lower() for m in _SINGLE_DAY_RE.finditer(chunk)
                if m.group(1).lower() != ref_day_name
            ]
            for day_name in subject_days:
                if day_name in _DAY_NAMES:
                    d = _resolve_day_of_week(day_name, ref_date)
                    entries.append(DayEntry(
                        date=d, times=ParsedTimes(), copy_from=copy_source,
                    ))
            continue

        # Find all day names in this chunk
        day_matches = list(_SINGLE_DAY_RE.finditer(chunk))
        if not day_matches:
            # No day reference in this chunk — skip or apply to ref_date
            continue

        # Extract the list of days mentioned
        days_in_chunk = [m.group(1).lower() for m in day_matches]

        # Get the "description" part — text after the last day name mention
        # (or after "and" joining them)
        last_day_end = 0
        for m in day_matches:
            last_day_end = max(last_day_end, m.end())

        # Also skip past connectors like "and", "I", "worked", commas after the day list
        description = chunk[last_day_end:].strip()
        description = re.sub(r'^[\s,]*(?:and\s+)?(?:I\s+)?(?:worked\s+)?', '', description, flags=re.IGNORECASE).strip()

        is_off = _is_off_text(description) or _is_off_text(chunk)
        parsed, chunk_label = parse_time_entry(description)

        for day_name in days_in_chunk:
            if day_name in _DAY_NAMES:
                d = _resolve_day_of_week(day_name, ref_date)
                entries.append(DayEntry(date=d, times=parsed, is_off=is_off, label=chunk_label))

    if not entries:
        parsed, label = parse_time_entry(text)
        return [DayEntry(date=ref_date, times=parsed, label=label)]
    return entries
