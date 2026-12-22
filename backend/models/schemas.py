"""Pydantic schemas for request validation and API responses."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from backend.security import validate_safe_bms_url, validate_safe_ntfy_server_url


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)


class UrlInspectRequest(BaseModel):
    url: str = Field(..., min_length=10, max_length=2000)

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return validate_safe_bms_url(v)


class WatchCreate(BaseModel):
    name: str = Field(default="", max_length=200)
    primary_url: str = Field(default="", max_length=2000)
    movie_url: str = Field(default="", max_length=2000)
    theatre_url: str = Field(default="", max_length=2000)
    showtime_url: str = Field(default="", max_length=2000)
    seat_layout_url: str = Field(default="", max_length=2000)

    movie_name: str = Field(default="", max_length=255)
    theatre_name: str = Field(default="", max_length=255)
    screen_number: str = Field(default="", max_length=64)
    city: str = Field(default="", max_length=100)
    show_date: str = Field(default="", max_length=32)
    showtime: str = Field(default="", max_length=32)

    preferred_row: str = Field(default="", max_length=64)
    seat_range_start: int | None = Field(default=None, ge=1, le=200)
    seat_range_end: int | None = Field(default=None, ge=1, le=200)
    min_consecutive_seats: int = Field(default=1, ge=1, le=20)
    interval_seconds: int = Field(default=120, ge=30, le=3600)
    is_simulated: bool = False

    @field_validator("primary_url", "movie_url", "theatre_url", "showtime_url", "seat_layout_url")
    @classmethod
    def validate_optional_bms_url(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            return ""
        return validate_safe_bms_url(cleaned)

    @field_validator("preferred_row")
    @classmethod
    def normalize_rows(cls, v: str) -> str:
        parts = [p.strip().upper() for p in (v or "").split(",") if p.strip()]
        return ",".join(parts)

    @model_validator(mode="after")
    def ensure_primary_and_range(self) -> WatchCreate:
        chosen = (
            self.primary_url
            or self.seat_layout_url
            or self.showtime_url
            or self.theatre_url
            or self.movie_url
        )
        if not chosen:
            raise ValueError("Provide at least one valid BookMyShow URL.")
        self.primary_url = chosen
        if (
            self.seat_range_start is not None
            and self.seat_range_end is not None
            and self.seat_range_end < self.seat_range_start
        ):
            raise ValueError("seat_range_end must be greater than or equal to seat_range_start.")
        return self


class WatchUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    primary_url: str | None = Field(default=None, max_length=2000)
    movie_url: str | None = Field(default=None, max_length=2000)
    theatre_url: str | None = Field(default=None, max_length=2000)
    showtime_url: str | None = Field(default=None, max_length=2000)
    seat_layout_url: str | None = Field(default=None, max_length=2000)

    movie_name: str | None = Field(default=None, max_length=255)
    theatre_name: str | None = Field(default=None, max_length=255)
    screen_number: str | None = Field(default=None, max_length=64)
    city: str | None = Field(default=None, max_length=100)
    show_date: str | None = Field(default=None, max_length=32)
    showtime: str | None = Field(default=None, max_length=32)

    preferred_row: str | None = Field(default=None, max_length=64)
    seat_range_start: int | None = Field(default=None, ge=1, le=200)
    seat_range_end: int | None = Field(default=None, ge=1, le=200)
    min_consecutive_seats: int | None = Field(default=None, ge=1, le=20)
    interval_seconds: int | None = Field(default=None, ge=30, le=3600)
    is_paused: bool | None = None

    @field_validator("primary_url", "movie_url", "theatre_url", "showtime_url", "seat_layout_url")
    @classmethod
    def validate_optional_bms_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return ""
        return validate_safe_bms_url(cleaned)

    @field_validator("preferred_row")
    @classmethod
    def normalize_rows(cls, v: str | None) -> str | None:
        if v is None:
            return None
        parts = [p.strip().upper() for p in v.split(",") if p.strip()]
        return ",".join(parts)


class WatchResponse(BaseModel):
    id: int
    name: str
    primary_url: str
    url_type: str
    movie_url: str
    theatre_url: str
    showtime_url: str
    seat_layout_url: str
    movie_name: str
    theatre_name: str
    screen_number: str
    city: str
    event_code: str
    venue_code: str
    session_id: str
    show_date: str
    showtime: str
    preferred_row: str
    seat_range_start: int | None
    seat_range_end: int | None
    min_consecutive_seats: int
    interval_seconds: int
    is_active: bool
    is_paused: bool
    is_simulated: bool
    status: str
    last_known_status: str
    reopen_cycle: int
    matched_seats: list[str]
    last_source: str
    last_attempted_check: datetime | None
    last_successful_check: datetime | None
    last_error: str
    last_error_code: str
    consecutive_errors: int
    action_url: str
    created_at: datetime
    updated_at: datetime


class ScreeningResponse(BaseModel):
    id: int
    watch_id: int
    movie_name: str
    theatre_name: str
    screen_number: str
    show_date: str
    showtime: str
    status: str
    available_seats_count: int | None
    seat_layout_url: str
    reopen_cycle: int
    is_simulated: bool
    last_seen_at: datetime


class AvailabilityHistoryResponse(BaseModel):
    id: int
    watch_id: int
    event_type: str
    previous_status: str
    new_status: str
    matched_seats: list[str]
    details: str
    is_simulated: bool
    detected_at: datetime


class NotificationHistoryResponse(BaseModel):
    id: int
    watch_id: int | None
    event_key: str
    channel: str
    availability_type: str
    title: str
    message: str
    verified_seats: list[str]
    action_url: str
    status: str
    error_detail: str
    is_simulated: bool
    is_test: bool
    sent_at: datetime


class CheckHistoryResponse(BaseModel):
    id: int
    watch_id: int
    success: bool
    resulting_status: str
    fetch_method: str
    http_status: int | None
    duration_ms: int | None
    summary: str
    error_code: str
    error_message: str
    is_simulated: bool
    checked_at: datetime


class WatchDetailResponse(BaseModel):
    watch: WatchResponse
    screenings: list[ScreeningResponse]
    availability_history: list[AvailabilityHistoryResponse]
    notification_history: list[NotificationHistoryResponse]
    check_history: list[CheckHistoryResponse]


class SettingsUpdateRequest(BaseModel):
    default_interval_seconds: int | None = Field(default=None, ge=30, le=3600)
    timezone: str | None = Field(default=None, max_length=64)
    fetch_mode: Literal["auto", "httpx", "playwright"] | None = None

    ntfy_enabled: bool | None = None
    ntfy_server_url: str | None = Field(default=None, max_length=500)
    ntfy_topic: str | None = Field(default=None, max_length=200)
    ntfy_priority: int | None = Field(default=None, ge=1, le=5)
    ntfy_token: str | None = Field(default=None, max_length=500)

    email_enabled: bool | None = None
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str | None = Field(default=None, max_length=255)
    smtp_password: str | None = Field(default=None, max_length=500)
    smtp_from_email: str | None = Field(default=None, max_length=255)
    smtp_use_tls: bool | None = None
    smtp_use_ssl: bool | None = None
    email_to: str | None = Field(default=None, max_length=500)

    @field_validator("ntfy_server_url")
    @classmethod
    def check_ntfy_url(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return v
        return validate_safe_ntfy_server_url(v)


class SimulationRequest(BaseModel):
    scenario: Literal[
        "sold_out",
        "available_showtime",
        "reopened",
        "available_seats",
        "waf_error",
    ]
    available_seats: list[str] | None = None
    showtimes: list[dict[str, Any]] | None = None
    note: str = Field(default="", max_length=300)


class DiscoverTheatresRequest(BaseModel):
    city_slug: str = Field(..., min_length=2, max_length=100)
    simulate: bool = False
    simulate_include_extra: bool = False


class ManualTheatreRequest(BaseModel):
    city_slug: str = Field(..., min_length=2, max_length=100)
    theatre_name: str = Field(default="", max_length=255)
    location: str = Field(default="", max_length=255)
    cinema_url: str = Field(..., min_length=10, max_length=2000)

    @field_validator("cinema_url")
    @classmethod
    def check_cinema_url(cls, v: str) -> str:
        return validate_safe_bms_url(v)


class CityCampaignCreate(BaseModel):
    name: str = Field(default="", max_length=255)
    city_slug: str = Field(..., min_length=2, max_length=100)
    theatre_ids: list[int] = Field(..., min_length=1)
    movie_name: str = Field(..., min_length=1, max_length=255)
    movie_url: str = Field(default="", max_length=2000)
    show_date: str = Field(default="", max_length=32)
    preferred_screen: str = Field(default="", max_length=64)
    preferred_showtime: str = Field(default="", max_length=32)
    preferred_row: str = Field(default="", max_length=64)
    seat_range_start: int | None = Field(default=None, ge=1, le=200)
    seat_range_end: int | None = Field(default=None, ge=1, le=200)
    min_consecutive_seats: int = Field(default=1, ge=1, le=20)
    interval_seconds: int = Field(default=120, ge=30, le=3600)
    auto_add_new_theatres: bool = True

    @field_validator("movie_url")
    @classmethod
    def validate_opt_movie_url(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            return ""
        return validate_safe_bms_url(cleaned)

    @field_validator("preferred_row")
    @classmethod
    def norm_rows(cls, v: str) -> str:
        parts = [p.strip().upper() for p in (v or "").split(",") if p.strip()]
        return ",".join(parts)

    @model_validator(mode="after")
    def validate_seat_range(self) -> CityCampaignCreate:
        if (
            self.seat_range_start is not None
            and self.seat_range_end is not None
            and self.seat_range_end < self.seat_range_start
        ):
            raise ValueError("seat_range_end must be greater than or equal to seat_range_start.")
        return self


class CampaignDiscoverNewRequest(BaseModel):
    simulate: bool = False
    simulate_include_extra: bool = True
