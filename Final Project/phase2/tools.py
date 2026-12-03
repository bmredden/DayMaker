"""
Phase 2 tools -- external data + side-effecting actions.

Everything here works with NO API keys:
  * Geocoding + weather ...... Open-Meteo (free, keyless)
  * Travel time .............. OSRM public demo server, with a straight-line
                               fallback if it's down
  * Web search ............... Tavily if TAVILY_API_KEY is set, else DuckDuckGo
                               (ddgs). Search failures never break the plan.
  * Calendar ................. Google Calendar "add event" links + an .ics file
                               (always), plus a real Google Calendar API insert
                               if GOOGLE_CALENDAR_API=1 and credentials.json exist.
  * Booking .................. MOCK only. Nothing is ever purchased.

The two side-effecting tools (mock_book, add_itinerary_to_calendar) are the
ones the HumanInTheLoopMiddleware pauses on in planner.py.
"""

from __future__ import annotations

import functools
import math
import os
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import requests
from langchain_core.tools import tool

HTTP_TIMEOUT = 15
OUTPUT_DIR = Path(__file__).parent / "output"

# Itineraries the booking agent is allowed to act on, keyed by id. The graph
# registers the approved itinerary here so the agent's tools only need an id
# (small local models are much more reliable passing one id than re-typing
# every stop's details).
ITINERARY_REGISTRY: dict[str, dict] = {}
BOOKINGS: dict[str, dict] = {}


# --------------------------------------------------------------------------
# Plain helpers (called directly by graph nodes, not by the LLM)
# --------------------------------------------------------------------------

def geocode(area: str) -> dict:
    """Area name -> {name, lat, lon, timezone}. Raises if nothing found."""
    r = requests.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": area.split(",")[0].strip(), "count": 1},
        timeout=HTTP_TIMEOUT,
    )
    r.raise_for_status()
    results = r.json().get("results") or []
    if not results:
        raise ValueError(f"Could not geocode area: {area!r}")
    top = results[0]
    return {
        "name": f"{top['name']}, {top.get('admin1', '')}".strip(", "),
        "lat": top["latitude"],
        "lon": top["longitude"],
        "timezone": top.get("timezone", "auto"),
    }


# WMO weather codes -> short words (subset that matters for a day trip)
_WMO = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "fog", 51: "drizzle", 53: "drizzle", 55: "drizzle",
    61: "rain", 63: "rain", 65: "heavy rain", 71: "snow", 73: "snow",
    75: "heavy snow", 80: "showers", 81: "showers", 82: "heavy showers",
    85: "snow showers", 86: "snow showers", 95: "thunderstorm",
    96: "thunderstorm", 99: "thunderstorm",
}


def get_hourly_weather(lat: float, lon: float, date: str) -> dict[int, dict]:
    """
    Hourly forecast for one date -> {hour: {temp_f, precip_pct, conditions}}.
    Returns {} if the date is outside Open-Meteo's ~16-day forecast window;
    callers treat that as "weather unknown", not "weather is fine".
    """
    params = {
        "latitude": lat, "longitude": lon,
        "hourly": "temperature_2m,precipitation_probability,weather_code",
        "temperature_unit": "fahrenheit", "timezone": "auto",
        "start_date": date, "end_date": date,
    }
    r = None
    for _ in range(2):  # one retry; Open-Meteo occasionally times out
        try:
            r = requests.get("https://api.open-meteo.com/v1/forecast", params=params, timeout=10)
            r.raise_for_status()
            break
        except requests.RequestException:
            r = None
    if r is None:
        return {}
    h = r.json().get("hourly", {})
    out = {}
    for t, temp, pp, code in zip(
        h.get("time", []), h.get("temperature_2m", []),
        h.get("precipitation_probability", []), h.get("weather_code", []),
    ):
        hour = int(t[11:13])
        out[hour] = {
            "temp_f": round(temp) if temp is not None else None,
            "precip_pct": pp if pp is not None else 0,
            "conditions": _WMO.get(code, f"code {code}"),
        }
    return out


def summarize_weather(hourly: dict[int, dict], start_h: int, end_h: int) -> str:
    if not hourly:
        return "Forecast unavailable for this date (more than ~16 days out?)."
    hrs = [hourly[h] for h in range(start_h, end_h + 1) if h in hourly]
    if not hrs:
        return "Forecast unavailable for these hours."
    temps = [h["temp_f"] for h in hrs if h.get("temp_f") is not None]
    wet = [f"{h}:00 {hourly[h]['conditions']} ({hourly[h]['precip_pct']}%)"
           for h in range(start_h, end_h + 1)
           if h in hourly and hourly[h]["precip_pct"] >= 40]
    s = f"{min(temps)}-{max(temps)}°F. " if temps else "Temperature unknown. "
    s += ("Wet hours: " + "; ".join(wet)) if wet else "Low chance of precipitation all day."
    return s


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    d = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(d))


WALK_KMH = 4.8        # about 3 mph
TRANSIT_FACTOR = 1.5  # buses are slower than driving...
TRANSIT_WAIT = 10     # ...plus waiting for one. No free transit router, so this is an estimate.


def _walk_minutes(a: tuple[float, float], b: tuple[float, float]) -> int:
    return max(5, math.ceil(_haversine_km(a, b) * 1.3 / WALK_KMH * 60))


def estimate_minutes(a: tuple[float, float], b: tuple[float, float], mode: str = "driving") -> int:
    """Fast offline estimate (driving ~40 km/h, 1.3 road-winding factor, +5 min parking).
    Used while the scheduler searches stop orders; real OSRM times are used for
    the final itinerary."""
    km = _haversine_km(a, b)
    if mode == "walking":
        return _walk_minutes(a, b)
    if km < 0.3:
        return 5
    drive = math.ceil(km * 1.3 / 40 * 60)
    if mode == "transit":
        return max(5, math.ceil(drive * TRANSIT_FACTOR) + TRANSIT_WAIT)
    return max(5, drive + 5)


@functools.lru_cache(maxsize=4096)
def travel_minutes(a: tuple[float, float], b: tuple[float, float], mode: str = "driving") -> tuple[int, str]:
    """Minutes between (lat, lon) points for driving, walking or transit.
    Returns (minutes, source)."""
    if mode == "walking" or _haversine_km(a, b) < 0.3:
        return _walk_minutes(a, b), "walk"
    try:
        r = requests.get(
            f"https://router.project-osrm.org/route/v1/driving/"
            f"{a[1]},{a[0]};{b[1]},{b[0]}",
            params={"overview": "false"}, timeout=HTTP_TIMEOUT,
        )
        r.raise_for_status()
        secs = r.json()["routes"][0]["duration"]
        if mode == "transit":
            return max(5, math.ceil(secs / 60 * TRANSIT_FACTOR) + TRANSIT_WAIT), "osrm-transit-estimate"
        return max(5, math.ceil(secs / 60) + 5), "osrm"  # +5 min parking
    except (requests.RequestException, KeyError, IndexError):
        return estimate_minutes(a, b, mode), "estimate"


def search_web(query: str, max_results: int = 3) -> list[dict]:
    """Returns [{title, url, snippet}]. Tavily if TAVILY_API_KEY is set, falling
    back to DuckDuckGo if Tavily fails. Never raises."""
    if os.getenv("TAVILY_API_KEY"):
        try:
            from langchain_tavily import TavilySearch
            res = TavilySearch(max_results=max_results).invoke({"query": query})
            return [{"title": x.get("title", ""), "url": x.get("url", ""),
                     "snippet": x.get("content", "")[:300]}
                    for x in res.get("results", [])]
        except Exception:
            pass  # fall through to DuckDuckGo
    try:
        from ddgs import DDGS
        return [{"title": x.get("title", ""), "url": x.get("href", ""),
                 "snippet": x.get("body", "")[:300]}
                for x in DDGS().text(query, max_results=max_results)]
    except Exception:
        return []


def gcal_link(title: str, start: datetime, end: datetime,
              location: str = "", details: str = "", tz: str = "") -> str:
    """Google Calendar 'add event' link -- the user clicks it to save."""
    fmt = "%Y%m%dT%H%M%S"
    params = {
        "action": "TEMPLATE", "text": title,
        "dates": f"{start.strftime(fmt)}/{end.strftime(fmt)}",
        "location": location, "details": details,
    }
    if tz:
        params["ctz"] = tz
    return "https://calendar.google.com/calendar/render?" + urlencode(params)


def _ics_escape(s: str) -> str:
    return (s.replace("\\", "\\\\").replace(";", "\\;")
             .replace(",", "\\,").replace("\n", "\\n"))


def write_ics(events: list[dict], path: Path) -> Path:
    """events: [{title, start, end, location, description}] (naive local datetimes)."""
    fmt = "%Y%m%dT%H%M%S"
    stamp = datetime.utcnow().strftime(fmt) + "Z"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//DayTripPlanner//EN"]
    for e in events:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uuid.uuid4()}@daytripplanner",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{e['start'].strftime(fmt)}",
            f"DTEND:{e['end'].strftime(fmt)}",
            f"SUMMARY:{_ics_escape(e['title'])}",
            f"LOCATION:{_ics_escape(e.get('location', ''))}",
            f"DESCRIPTION:{_ics_escape(e.get('description', ''))}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return path


def _google_calendar_insert(events: list[dict], tz: str) -> list[str]:
    """
    Optional real Google Calendar API insert. Enabled with GOOGLE_CALENDAR_API=1.
    Needs: pip install google-api-python-client google-auth-oauthlib
    and an OAuth "Desktop app" credentials.json next to this file.
    Returns the htmlLink of each created event.
    """
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    scopes = ["https://www.googleapis.com/auth/calendar.events"]
    here = Path(__file__).parent
    token_path, cred_path = here / "token.json", here / "credentials.json"
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), scopes)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            creds = InstalledAppFlow.from_client_secrets_file(
                str(cred_path), scopes).run_local_server(port=0)
        token_path.write_text(creds.to_json())
    service = build("calendar", "v3", credentials=creds)
    links = []
    for e in events:
        body = {
            "summary": e["title"], "location": e.get("location", ""),
            "description": e.get("description", ""),
            "start": {"dateTime": e["start"].isoformat(), "timeZone": tz},
            "end": {"dateTime": e["end"].isoformat(), "timeZone": tz},
        }
        created = service.events().insert(calendarId="primary", body=body).execute()
        links.append(created.get("htmlLink", ""))
    return links


# --------------------------------------------------------------------------
# LLM-callable tools (used by the booking agent in planner.py)
# --------------------------------------------------------------------------

@tool
def web_search(query: str) -> str:
    """Search the web for up-to-date info (hours, closures, events, reservation policy)."""
    results = search_web(query)
    if not results:
        return "No web results available."
    return "\n".join(f"- {r['title']} ({r['url']}): {r['snippet']}" for r in results)


@tool
def mock_book(itinerary_id: str, stop_name: str, party_size: int = 1) -> str:
    """
    Place a MOCK reservation hold for one stop in an approved itinerary.
    This never charges money or buys tickets -- it returns a fake confirmation
    code and the venue link where the human can complete any purchase themselves.
    """
    itin = ITINERARY_REGISTRY.get(itinerary_id)
    if not itin:
        return f"ERROR: unknown itinerary_id {itinerary_id!r}."
    stop = next((s for s in itin["stops"]
                 if s["name"].lower() == stop_name.strip().lower()), None)
    if not stop:
        names = ", ".join(s["name"] for s in itin["stops"])
        return f"ERROR: {stop_name!r} is not in this itinerary. Stops: {names}"
    if not stop.get("reservation"):
        return f"{stop['name']} does not take reservations -- no booking needed."
    for code, b in BOOKINGS.items():  # idempotent: same stop twice -> same hold
        if b["itinerary_id"] == itinerary_id and b["stop"] == stop["name"] and b.get("status") != "released":
            return f"Already held: {code} for {stop['name']} at {stop['start']}. No payment taken."
    code = "MOCK-" + uuid.uuid4().hex[:6].upper()
    BOOKINGS[code] = {"itinerary_id": itinerary_id, "stop": stop["name"],
                      "time": stop["start"], "party_size": party_size}
    cost_note = (f" Estimated ${stop['cost'] * party_size:.2f} is NOT charged; "
                 f"pay at the venue or via {stop.get('url') or 'the venue website'}."
                 if stop["cost"] else "")
    partner = " Hotel partner -- the concierge desk can confirm this hold." if stop.get("hotel_partner") else ""
    return (f"MOCK HOLD {code}: {stop['name']} at {stop['start']} for "
            f"{party_size}. No payment taken.{cost_note}{partner}")


@tool
def add_itinerary_to_calendar(itinerary_id: str) -> str:
    """
    Add every stop of an approved itinerary to the user's calendar. Produces
    one Google Calendar link per stop and a downloadable .ics file (and real
    Google Calendar events if the API is configured).
    """
    itin = ITINERARY_REGISTRY.get(itinerary_id)
    if not itin:
        return f"ERROR: unknown itinerary_id {itinerary_id!r}."
    if itin.get("calendared"):  # idempotent
        return f"Itinerary {itinerary_id} is already on the calendar; nothing added."
    itin["calendared"] = True
    date = itin["date"]
    events = []
    for s in itin["stops"]:
        start = datetime.strptime(f"{date} {s['start']}", "%Y-%m-%d %H:%M")
        end = datetime.strptime(f"{date} {s['end']}", "%Y-%m-%d %H:%M")
        desc = s.get("why", "")
        if s.get("url"):
            desc += f"\n{s['url']}"
        events.append({"title": s["name"], "start": start, "end": end,
                       "location": s.get("address", ""), "description": desc})

    ics = write_ics(events, OUTPUT_DIR / f"trip_{itinerary_id}.ics")
    lines = [f"Calendar file: {ics.resolve()}"]
    for e in events:
        lines.append(f"- {e['start']:%H:%M} {e['title']}: "
                     f"{gcal_link(e['title'], e['start'], e['end'], e['location'], e['description'], itin.get('timezone', ''))}")

    if os.getenv("GOOGLE_CALENDAR_API") == "1":
        try:
            links = _google_calendar_insert(events, itin.get("timezone", "UTC"))
            lines.append("Created in Google Calendar:")
            lines += [f"- {l}" for l in links]
        except Exception as ex:  # keep the links/ics even if the API fails
            lines.append(f"(Google Calendar API insert failed: {ex})")
    return "\n".join(lines)
