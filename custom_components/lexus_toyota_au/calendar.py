"""Calendar entity for recurring Lexus/Toyota charge schedules."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.components.calendar import CalendarEntity, CalendarEvent  # type: ignore
from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.core import HomeAssistant  # type: ignore
from homeassistant.helpers.entity_platform import AddEntitiesCallback  # type: ignore
from homeassistant.util import dt as dt_util  # type: ignore

from .const import DOMAIN
from .coordinator import LexusAUCoordinator
from .entity import LexusAUEntity

LOGGER = logging.getLogger(__name__)

_WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


@dataclass(frozen=True)
class _Schedule:
    start_time: time
    weekdays: frozenset[int]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the vehicle charge schedule calendar."""
    coordinator: LexusAUCoordinator = hass.data[DOMAIN][entry.entry_id]
    if coordinator.data.vehicle.supports_ev_data:
        async_add_entities([LexusAUChargeCalendar(coordinator)])


class LexusAUChargeCalendar(LexusAUEntity, CalendarEntity):
    """Expose the vehicle's weekly start/finish charge schedule as events."""

    _attr_translation_key = "charge_schedule"
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: LexusAUCoordinator) -> None:
        super().__init__(coordinator, "charge_schedule")

    @property
    def event(self) -> CalendarEvent | None:
        """Return the current or next scheduled charging window."""
        timezone = ZoneInfo(self.hass.config.time_zone)
        now = dt_util.now().astimezone(timezone)
        events = _events_for_range(
            self.coordinator.data.electric_status,
            now.date() - timedelta(days=1),
            now.date() + timedelta(days=7),
            timezone,
        )
        return next((event for event in events if event.end > now), None)

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return schedule occurrences overlapping the requested time range."""
        timezone = ZoneInfo(hass.config.time_zone)
        range_start = _as_local_datetime(start_date, timezone)
        range_end = _as_local_datetime(end_date, timezone)
        events = _events_for_range(
            self.coordinator.data.electric_status,
            range_start.date(),
            range_end.date(),
            timezone,
        )
        return [event for event in events if event.start < range_end and event.end > range_start]


def _events_for_range(
    electric_status: dict[str, Any] | None,
    first_day: date,
    last_day: date,
    timezone: ZoneInfo,
) -> list[CalendarEvent]:
    schedules = _charge_schedules(electric_status)
    starts = _schedules_of_type(schedules, 1)
    finishes = _schedules_of_type(schedules, 2)
    events: list[CalendarEvent] = []

    for start in starts:
        for finish in finishes:
            for day_offset in range((last_day - first_day).days + 1):
                event_day = first_day + timedelta(days=day_offset)
                if event_day.weekday() not in start.weekdays.intersection(finish.weekdays):
                    continue
                if start.start_time >= finish.start_time:
                    continue

                event_start = datetime.combine(event_day, start.start_time, timezone)
                event_end = datetime.combine(event_day, finish.start_time, timezone)
                events.append(
                    CalendarEvent(
                        summary=(
                            f"EV charge (start at {start.start_time:%H:%M}, "
                            f"finish by {finish.start_time:%H:%M})"
                        ),
                        start=event_start,
                        end=event_end,
                        uid=f"charge-{event_day.isoformat()}-{start.start_time:%H%M}-{finish.start_time:%H%M}",
                    )
                )
    return sorted(events, key=lambda event: event.start)


def _charge_schedules(electric_status: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(electric_status, dict):
        return []
    payload = electric_status.get("payload", electric_status)
    vehicle_info = payload.get("vehicleInfo") if isinstance(payload, dict) else None
    schedule_data = vehicle_info.get("timerChargeInfo") if isinstance(vehicle_info, dict) else None
    if not isinstance(schedule_data, list):
        return []
    return [item for item in schedule_data if isinstance(item, dict)]


def _schedules_of_type(schedules: list[dict[str, Any]], setting_id: int) -> list[_Schedule]:
    result: list[_Schedule] = []
    for item in schedules:
        item_setting_id = item.get("settingId")
        if (
            item.get("enabled") is not True
            or isinstance(item_setting_id, bool)
            or item_setting_id != setting_id
        ):
            continue
        start_time = _parse_schedule_time(item.get("startTime"))
        weekdays = _parse_weekdays(item.get("daysOfTheWeek"))
        if start_time is None or not weekdays:
            LOGGER.warning("Skipping invalid enabled charge schedule (settingId=%s)", setting_id)
            continue
        result.append(_Schedule(start_time, weekdays))
    return result


def _parse_schedule_time(value: Any) -> time | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = time.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is None else None


def _parse_weekdays(value: Any) -> frozenset[int]:
    if not isinstance(value, list):
        return frozenset()
    return frozenset(
        _WEEKDAYS[day.casefold()]
        for day in value
        if isinstance(day, str) and day.casefold() in _WEEKDAYS
    )


def _as_local_datetime(value: datetime, timezone: ZoneInfo) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone)
    return value.astimezone(timezone)
