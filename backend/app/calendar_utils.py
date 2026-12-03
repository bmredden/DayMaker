"""
Calendar output. For the POC we generate Google Calendar "add event" links
and an .ics file, which need no OAuth. Phase 2 team can swap in the real
Google Calendar API in `create_calendar_events` (it is only ever called
AFTER the traveler approves).
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from .schemas import CalendarEvent, Itinerary

# plan_id -> itinerary the traveler approved. Only these can be exported as .ics.
APPROVED: dict[str, Itinerary] = {}


def _dt(date: str, hhmm: str) -> datetime:
    return datetime.strptime(f"{date} {hhmm}", "%Y-%m-%d %H:%M")


def create_calendar_events(itin: Itinerary) -> list[CalendarEvent]:
    events = []
    for s in itin.stops:
        start, end = _dt(itin.date, s.start), _dt(itin.date, s.end)
        fmt = "%Y%m%dT%H%M%S"
        details = f"{s.place.description}\n\n{s.notes}\n\nPlanned by DayMaker."
        if s.booking_url:
            details += f"\nBooking: {s.booking_url}"
        q = urlencode({
            "action": "TEMPLATE",
            "text": f"DayMaker: {s.place.name}",
            "dates": f"{start.strftime(fmt)}/{end.strftime(fmt)}",
            "details": details,
            "location": s.place.address,
            "ctz": "America/Denver",
        })
        events.append(CalendarEvent(
            stop_id=s.id, title=s.place.name, start=start.isoformat(), end=end.isoformat(),
            location=s.place.address, google_calendar_url=f"https://calendar.google.com/calendar/render?{q}",
        ))
    return events


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> list[str]:
    """RFC 5545: content lines are at most 75 octets; continuation lines start with a space."""
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    out.append(cur.decode("utf-8"))
    return [out[0]] + [" " + x for x in out[1:]]


# Mountain Time with its daylight-saving rules, so every calendar app (Outlook
# included) places events correctly even if it doesn't know the TZID.
_VTIMEZONE = [
    "BEGIN:VTIMEZONE", "TZID:America/Denver",
    "BEGIN:DAYLIGHT", "TZOFFSETFROM:-0700", "TZOFFSETTO:-0600", "TZNAME:MDT",
    "DTSTART:19700308T020000", "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU", "END:DAYLIGHT",
    "BEGIN:STANDARD", "TZOFFSETFROM:-0600", "TZOFFSETTO:-0700", "TZNAME:MST",
    "DTSTART:19701101T020000", "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU", "END:STANDARD",
    "END:VTIMEZONE",
]

# plan_id -> calendar key (the trip id). Phase 2 makes a new plan_id on every
# replan, but the traveler's calendar should treat it as the same day.
CAL_KEYS: dict[str, str] = {}

# Every stop ever exported per calendar key, so a later export can cancel the
# ones that were dropped. Saved to disk so it survives restarts.
_HISTORY_FILE = Path(__file__).resolve().parents[1] / "data" / "calendar_history.json"
_history_lock = threading.Lock()


def _history_update(key: str, itin: Itinerary) -> dict[str, dict]:
    """Record this export's stops; return earlier stops that are no longer in the plan."""
    with _history_lock:
        try:
            hist = json.loads(_HISTORY_FILE.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            hist = {}
        seen = hist.setdefault(key, {})
        current = {s.place.id for s in itin.stops}
        dropped = {pid: v for pid, v in seen.items() if pid not in current}
        for s in itin.stops:
            seen[s.place.id] = {"name": s.place.name, "date": itin.date, "start": s.start, "end": s.end}
        try:
            _HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            _HISTORY_FILE.write_text(json.dumps(hist), encoding="utf-8")
        except OSError:
            pass  # cancelling dropped stops is a nicety; never fail the download
        return dropped


def build_ics(itin: Itinerary, key: str | None = None) -> str:
    """One .ics for the whole day. Event UIDs are stable per stop within a
    trip, so re-importing an updated plan updates events instead of
    duplicating them, and stops that were dropped are sent as CANCELLED."""
    key = key or CAL_KEYS.get(itin.plan_id) or itin.plan_id
    dropped = _history_update(key, itin)
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    seq = str(int(now.timestamp()) // 60 - 29_000_000)  # grows with every export
    fmt = "%Y%m%dT%H%M%S"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//DayMaker//POC//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", *_VTIMEZONE]

    def event(uid: str, date: str, start: str, end: str, extra: list[str]) -> list[str]:
        return ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}", f"SEQUENCE:{seq}",
                f"DTSTART;TZID=America/Denver:{_dt(date, start).strftime(fmt)}",
                f"DTEND;TZID=America/Denver:{_dt(date, end).strftime(fmt)}", *extra, "END:VEVENT"]

    for s in itin.stops:
        lines += event(f"{key}-{s.place.id}@daymaker", itin.date, s.start, s.end, [
            f"SUMMARY:{_esc('DayMaker: ' + s.place.name)}",
            f"LOCATION:{_esc(s.place.address)}",
            f"DESCRIPTION:{_esc((s.place.description + ' ' + s.notes).strip())}",
        ])
    for pid, old in dropped.items():
        lines += event(f"{key}-{pid}@daymaker", old["date"], old["start"], old["end"], [
            f"SUMMARY:{_esc('Cancelled: ' + old['name'])}", "STATUS:CANCELLED",
        ])
    lines.append("END:VCALENDAR")
    return "\r\n".join(part for line in lines for part in _fold(line)) + "\r\n"
