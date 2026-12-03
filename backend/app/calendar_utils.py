"""
Calendar output. For the POC we generate Google Calendar "add event" links
and an .ics file, which need no OAuth. Phase 2 team can swap in the real
Google Calendar API in `create_calendar_events` (it is only ever called
AFTER the traveler approves).
"""
from __future__ import annotations

from datetime import datetime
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


def build_ics(itin: Itinerary) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//DayMaker//POC//EN", "CALSCALE:GREGORIAN"]
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    for s in itin.stops:
        start, end = _dt(itin.date, s.start), _dt(itin.date, s.end)
        lines += [
            "BEGIN:VEVENT",
            f"UID:{itin.plan_id}-{s.id}@daymaker",
            f"DTSTAMP:{stamp}",
            f"DTSTART;TZID=America/Denver:{start.strftime('%Y%m%dT%H%M%S')}",
            f"DTEND;TZID=America/Denver:{end.strftime('%Y%m%dT%H%M%S')}",
            f"SUMMARY:{_esc('DayMaker: ' + s.place.name)}",
            f"LOCATION:{_esc(s.place.address)}",
            f"DESCRIPTION:{_esc(s.place.description + ' ' + s.notes)}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
