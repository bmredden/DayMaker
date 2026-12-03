"""
Shared request/response models. This is the API contract between the
frontend and the Phase 1 / Phase 2 code. See API_CONTRACT.md for examples.
"""
from __future__ import annotations

from datetime import date as Date, datetime, timedelta
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


# ---------- Inputs ----------

class TripPreferences(BaseModel):
    area: str = Field("Anywhere", description='"Anywhere", a region ("Utah County"), or an area ("Park City"); see GET /api/areas')
    date: str = Field(..., description="YYYY-MM-DD")
    start_time: str = Field("09:00", description="HH:MM, 24h")
    end_time: str = Field("21:00", description="HH:MM, 24h")
    budget: float = Field(100, ge=0, le=5000, description="Total budget per person, USD")
    party_size: int = Field(2, ge=1, le=20)
    vibes: list[str] = Field(default_factory=list, description="e.g. relaxed, adventurous, romantic")
    food_prefs: list[str] = Field(default_factory=list, description="cuisines or dietary needs, e.g. mexican, vegetarian")
    transport: Literal["driving", "transit", "walking"] = "driving"
    notes: str = Field("", description="Free-text request, e.g. 'we love views and hate crowds'")
    kids: bool = Field(False, description="Only kid-friendly places")
    indoor_only: bool = Field(False, description="Only indoor places (rainy or very cold day)")

    @field_validator("date")
    @classmethod
    def _check_date(cls, v: str) -> str:
        try:
            d = Date.fromisoformat(v)
        except ValueError:
            raise ValueError("Date must look like 2026-12-05.") from None
        if d < Date.today():
            raise ValueError("That date has already passed. Pick today or a later day.")
        if d > Date.today() + timedelta(days=365):
            raise ValueError("Pick a date within the next year.")
        return v

    @field_validator("start_time", "end_time")
    @classmethod
    def _check_time(cls, v: str) -> str:
        try:
            datetime.strptime(v, "%H:%M")
        except ValueError:
            raise ValueError("Times must look like 09:30 (24-hour).") from None
        return v

    @model_validator(mode="after")
    def _check_window(self) -> "TripPreferences":
        start = datetime.strptime(self.start_time, "%H:%M")
        end = datetime.strptime(self.end_time, "%H:%M")
        if (end - start).total_seconds() < 2 * 3600:
            raise ValueError("Give the day at least 2 hours: the end time must be 2+ hours after the start time.")
        return self


# ---------- Places (Phase 1 output) ----------

class Hours(BaseModel):
    open: str
    close: str


class Place(BaseModel):
    id: str
    name: str
    category: Literal["activity", "food"]
    subcategory: str = ""
    description: str = ""
    address: str = ""
    lat: float
    lng: float
    price_level: int = 0            # 0 = free ... 3 = $$$
    est_cost: float = 0             # per person, USD
    duration_min: int = 60
    indoor: bool = True
    hours: Optional[Hours] = None
    tags: list[str] = Field(default_factory=list)
    vibes: list[str] = Field(default_factory=list)
    cuisine: list[str] = Field(default_factory=list)
    dietary: list[str] = Field(default_factory=list)
    meals: list[str] = Field(default_factory=list)
    booking_required: bool = False
    url: str = ""
    area: str = ""                  # e.g. "Park City"
    region: str = ""                # e.g. "Wasatch Back"
    kid_friendly: bool = True
    hotel_partner: bool = False


class SearchResult(Place):
    score: float = Field(0, description="Similarity / relevance score, 0-1")
    semantic_score: Optional[float] = None
    keyword_score: Optional[float] = None
    match_reasons: list[str] = Field(default_factory=list)


class SearchResponse(BaseModel):
    results: list[SearchResult]
    engine: str = "mock"
    took_ms: int = 0
    query_text: str = ""
    filtered_out: dict[str, int] = Field(default_factory=dict, description="Hard-filter drop counts, e.g. {'closed that day': 3}")


class AreaGroup(BaseModel):
    region: str
    areas: list[str]


# ---------- Itinerary (Phase 2 output) ----------

class Weather(BaseModel):
    condition: str            # "sunny", "rain", "snow", "cloudy"...
    summary: str
    high_f: float
    low_f: float
    precip_chance: int        # 0-100


class Travel(BaseModel):
    minutes: int
    mode: str
    distance_mi: float


class Stop(BaseModel):
    id: str
    place: Place
    start: str                # HH:MM
    end: str                  # HH:MM
    travel_from_prev: Optional[Travel] = None
    est_cost: float = 0       # per person
    notes: str = ""
    booking_url: str = ""     # link the USER can use to book (agent never books)


class Itinerary(BaseModel):
    plan_id: str
    version: int = 1
    date: str
    area: str
    weather: Optional[Weather] = None
    stops: list[Stop]
    total_cost: float
    budget: float
    party_size: int = 1
    warnings: list[str] = Field(default_factory=list)
    summary: str = ""
    status: Literal["draft", "approved", "rejected"] = "draft"


# ---------- Replan / approve ----------

class ReplanTrigger(BaseModel):
    type: Literal["weather", "running_late", "closed", "custom"]
    details: dict[str, Any] = Field(default_factory=dict)
    # weather:      {"condition": "rain"}
    # running_late: {"minutes": 45}
    # closed:       {"stop_id": "stop-2"}
    # custom:       {"message": "swap lunch for something vegetarian"}


class ReplanRequest(BaseModel):
    prefs: TripPreferences
    itinerary: Itinerary
    trigger: ReplanTrigger


class ReviewRequest(BaseModel):
    action: Literal["approve", "revise", "cancel"]
    feedback: str = ""


class Decision(BaseModel):
    type: Literal["approve", "reject"]
    message: str = ""


class ActionsRequest(BaseModel):
    decisions: list[Decision]   # one per pending request, same order


class ApproveRequest(BaseModel):
    itinerary: Itinerary
    approved: bool
    approver: str = "traveler"
    feedback: str = ""


class CalendarEvent(BaseModel):
    stop_id: str
    title: str
    start: str               # ISO local datetime
    end: str
    location: str
    google_calendar_url: str


class ApproveResponse(BaseModel):
    plan_id: str
    status: Literal["approved", "rejected"]
    calendar_events: list[CalendarEvent] = Field(default_factory=list)
    ics_url: str = ""
    message: str = ""


class BookRequest(BaseModel):
    plan_id: str
    stop_id: str


class GuardrailResponse(BaseModel):
    blocked: bool
    guardrail: str
    message: str
    safe_alternative: str = ""


# ---------- Group sharing ----------

class ShareRequest(BaseModel):
    organizer: str = Field("", max_length=60, description="Name shown to invitees, e.g. 'Bentley'")


class RSVPRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    status: Literal["going", "maybe", "no"]


class RSVP(BaseModel):
    name: str
    status: Literal["going", "maybe", "no"]
    at: float


class ShareView(BaseModel):
    token: str
    organizer: str = ""
    created: float
    itinerary: Itinerary
    calendar_events: list[CalendarEvent] = Field(default_factory=list)
    ics_url: str
    rsvps: list[RSVP] = Field(default_factory=list)
    plan_changed: bool = Field(False, description="The organizer replanned after sharing this link")
    newer_token: str = Field("", description="A newer invite link for the same trip, if one was made")
