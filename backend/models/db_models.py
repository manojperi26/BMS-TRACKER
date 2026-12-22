"""SQLAlchemy ORM models for persistent BookMyShow monitoring state."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Watch(Base):
    """User-configured monitoring task for a movie/theatre/showtime/seat layout."""

    __tablename__ = "watches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    campaign_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("city_campaigns.id", ondelete="CASCADE"), nullable=True, index=True
    )
    theatre_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("discovered_theatres.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Source URLs (at least one primary URL is required)
    primary_url: Mapped[str] = mapped_column(Text, nullable=False)
    url_type: Mapped[str] = mapped_column(String(32), nullable=False, default="movie")
    movie_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    theatre_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    showtime_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    seat_layout_url: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Extracted / configured screening descriptors
    movie_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    theatre_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    screen_number: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    city: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    event_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    venue_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    show_date: Mapped[str] = mapped_column(String(32), nullable=False, default="")  # YYYY-MM-DD
    showtime: Mapped[str] = mapped_column(String(32), nullable=False, default="")   # e.g. 07:30 PM

    # Seat matching conditions
    preferred_row: Mapped[str] = mapped_column(String(64), nullable=False, default="")  # e.g. K or K,L
    seat_range_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seat_range_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_consecutive_seats: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    # Monitoring configuration & runtime state
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Current status: AVAILABLE | SOLD_OUT | WAITING | ERROR | PAUSED
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="WAITING")
    last_known_status: Mapped[str] = mapped_column(String(32), nullable=False, default="WAITING")
    reopen_cycle: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_matched_seats_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    last_showtime_signature: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_source: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    last_attempted_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_successful_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_error_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    consecutive_errors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    screenings: Mapped[list[Screening]] = relationship(
        back_populates="watch", cascade="all, delete-orphan"
    )
    availability_events: Mapped[list[AvailabilityHistory]] = relationship(
        back_populates="watch", cascade="all, delete-orphan"
    )
    notifications: Mapped[list[NotificationHistory]] = relationship(
        back_populates="watch", cascade="all, delete-orphan"
    )
    checks: Mapped[list[CheckHistory]] = relationship(
        back_populates="watch", cascade="all, delete-orphan"
    )
    campaign: Mapped[CityCampaign | None] = relationship(back_populates="watches")
    theatre: Mapped[DiscoveredTheatre | None] = relationship(back_populates="watches")


class Screening(Base):
    """Individual screening tracked under a watch."""

    __tablename__ = "screenings"
    __table_args__ = (
        UniqueConstraint(
            "watch_id", "theatre_name", "screen_number", "show_date", "showtime",
            name="uq_screening_identity",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    watch_id: Mapped[int] = mapped_column(Integer, ForeignKey("watches.id", ondelete="CASCADE"), nullable=False, index=True)
    movie_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    theatre_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    screen_number: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    show_date: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    showtime: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="WAITING")
    available_seats_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seat_layout_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reopen_cycle: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    watch: Mapped[Watch] = relationship(back_populates="screenings")


class AvailabilityHistory(Base):
    """Log of meaningful availability state transitions."""

    __tablename__ = "availability_history"
    __table_args__ = (
        Index("ix_avail_watch_created", "watch_id", "detected_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    watch_id: Mapped[int] = mapped_column(Integer, ForeignKey("watches.id", ondelete="CASCADE"), nullable=False)
    screening_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("screenings.id", ondelete="SET NULL"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)  # NEW_SHOWTIME | REOPENED | SEAT_MATCH | SOLD_OUT | STATUS_CHANGE
    previous_status: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    new_status: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    matched_seats_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    details: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    watch: Mapped[Watch] = relationship(back_populates="availability_events")


class NotificationHistory(Base):
    """Sent notification records and deduplication keys (persisted across restarts)."""

    __tablename__ = "notification_history"
    __table_args__ = (
        UniqueConstraint("event_key", "channel", name="uq_notification_event_channel"),
        Index("ix_notif_watch_sent", "watch_id", "sent_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    watch_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("watches.id", ondelete="CASCADE"), nullable=True)
    event_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)  # ntfy | email
    availability_type: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    verified_seats_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    action_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="SENT")  # SENT | FAILED | SKIPPED
    error_detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    watch: Mapped[Watch | None] = relationship(back_populates="notifications")


class CheckHistory(Base):
    """Every successful and failed monitoring check attempt."""

    __tablename__ = "check_history"
    __table_args__ = (
        Index("ix_check_watch_time", "watch_id", "checked_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    watch_id: Mapped[int] = mapped_column(Integer, ForeignKey("watches.id", ondelete="CASCADE"), nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    resulting_status: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    fetch_method: Mapped[str] = mapped_column(String(32), nullable=False, default="")  # httpx | playwright | simulator
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    error_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    watch: Mapped[Watch] = relationship(back_populates="checks")


class AppSetting(Base):
    """Key-value persistent application settings (overrides .env defaults)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class DiscoveredTheatre(Base):
    """Persisted BookMyShow theatres discovered (or manually added) per city."""

    __tablename__ = "discovered_theatres"
    __table_args__ = (
        UniqueConstraint("city_slug", "normalized_key", name="uq_city_theatre_key"),
        Index("ix_theatre_city_name", "city_slug", "theatre_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    city_slug: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    city_code: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    city_name: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    normalized_key: Mapped[str] = mapped_column(String(200), nullable=False)
    venue_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    theatre_name: Mapped[str] = mapped_column(String(255), nullable=False)
    location: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    cinema_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_supported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    support_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="live-bms-html")
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    watches: Mapped[list[Watch]] = relationship(back_populates="theatre")


class CityCampaign(Base):
    """City-wide movie monitoring campaign spawning independent per-theatre watches."""

    __tablename__ = "city_campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    city_slug: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    city_code: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    city_name: Mapped[str] = mapped_column(String(100), nullable=False, default="")

    movie_name: Mapped[str] = mapped_column(String(255), nullable=False)
    movie_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    event_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    show_date: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    preferred_screen: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    preferred_showtime: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    preferred_row: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    seat_range_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seat_range_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_consecutive_seats: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    auto_add_new_theatres: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_discovery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_discovery_error: Mapped[str] = mapped_column(Text, nullable=False, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    watches: Mapped[list[Watch]] = relationship(back_populates="campaign", cascade="all, delete-orphan")

