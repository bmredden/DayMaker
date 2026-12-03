"""
Shared request/response models. This is the API contract between the
frontend and the Phase 1 / Phase 2 code. See API_CONTRACT.md for examples.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


# ---------- Inputs ----------

class TripPreferences(BaseModel):
    area: str = "Salt Lake City, UT"
    date: str = Field(..., description="YYYY-MM-DD")
    start_time: str = Field("09:00", description="HH:MM, 24h")
    end_time: str = Field("21:00", description="HH:MM, 24h")
    budget: float = Field(100, description="Total budget per person, USD")
    party_size: int = 2
    vibes: list[str] = Field(default_factory=list, description="e.g. relaxed, adventurous, romantic")
    food_prefs: list[str] = Field(default_factory=list, description="cuisines or dietary needs, e.g. mexican, vegetarian")
    transport: Literal["driving", "transit", "walking"] = "driving"
    notes: str = Field("", description="Free-text request, e.g. 'we love views and hate crowds'")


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


class SearchResult(Place):
    score: float = Field(0, description="Similarity / relevance score, 0-1")
    match_reasons: list[str] = Field(default_factory=list)


class SearchResponse(BaseModel):
    results: list[SearchResult]
    engine: str = "mock"
    took_ms: int = 0
    query_text: str = ""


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
