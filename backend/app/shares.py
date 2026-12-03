"""
Group sharing: a booked itinerary can be turned into an invite link.

Anyone with the link sees a read-only copy of the day, can add it to their
own calendar (.ics or Google Calendar links), and can RSVP. Shares are saved
to backend/data/shares.json so links keep working after a backend restart.

A share is a snapshot: if the traveler replans later, they create a new link.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from pathlib import Path

from .schemas import Itinerary

STORE = Path(__file__).resolve().parents[1] / "data" / "shares.json"
_lock = threading.Lock()


def _load() -> dict[str, dict]:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save(shares: dict[str, dict]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(shares, indent=1), encoding="utf-8")
    tmp.replace(STORE)


def create(itin: Itinerary, organizer: str, trip_id: str = "") -> dict:
    """Save a snapshot of the itinerary and return the new share."""
    with _lock:
        shares = _load()
        # One link per itinerary version: sharing the same plan twice reuses it.
        for token, s in shares.items():
            if s["itinerary"]["plan_id"] == itin.plan_id and s["itinerary"]["version"] == itin.version:
                if organizer and s.get("organizer") != organizer:
                    s["organizer"] = organizer
                    _save(shares)
                return {"token": token, **s}
        token = secrets.token_urlsafe(6)
        shares[token] = {
            "itinerary": itin.model_copy(update={"status": "approved"}).model_dump(),
            "trip_id": trip_id,
            "organizer": organizer,
            "created": time.time(),
            "rsvps": [],
        }
        _save(shares)
        return {"token": token, **shares[token]}


def newer_than(token: str) -> str:
    """Token of the most recent link made later for the same trip, or ''."""
    shares = _load()
    s = shares.get(token)
    if not s or not s.get("trip_id"):
        return ""
    later = [(o["created"], t) for t, o in shares.items()
             if o.get("trip_id") == s["trip_id"] and o["created"] > s["created"]]
    return max(later)[1] if later else ""


def get(token: str) -> dict | None:
    s = _load().get(token)
    return {"token": token, **s} if s else None


def rsvp(token: str, name: str, status: str) -> dict | None:
    """Add or update one person's reply (matched by name, ignoring case)."""
    with _lock:
        shares = _load()
        s = shares.get(token)
        if not s:
            return None
        key = name.strip().lower()
        s["rsvps"] = [r for r in s["rsvps"] if r["name"].strip().lower() != key]
        s["rsvps"].append({"name": name.strip(), "status": status, "at": time.time()})
        _save(shares)
        return {"token": token, **s}
