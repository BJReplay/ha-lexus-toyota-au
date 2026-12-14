"""Tests for recurring vehicle charging schedule events."""

import importlib
import unittest
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import test_climate_preferences


@dataclass
class _CalendarEvent:
    summary: str
    start: datetime
    end: datetime
    uid: str | None = None


test_climate_preferences._stub_module(
    "homeassistant.components.calendar",
    CalendarEntity=type("CalendarEntity", (), {}),
    CalendarEvent=_CalendarEvent,
)
test_climate_preferences._stub_module(
    "homeassistant.util",
    dt=SimpleNamespace(
        DEFAULT_TIME_ZONE=ZoneInfo("Australia/Melbourne"),
        now=lambda: datetime.now(ZoneInfo("Australia/Melbourne")),
    ),
)

_calendar = importlib.import_module("custom_components.lexus_toyota_au.calendar")


def _electric_status(
    start_days: list[str] | None = None,
    finish_days: list[str] | None = None,
    *,
    start_time: str = "11:05",
    finish_time: str = "14:00",
    start_enabled: bool = True,
    finish_enabled: bool = True,
) -> dict:
    return {
        "payload": {
            "vehicleInfo": {
                "timerChargeInfo": [
                    {
                        "settingId": 1,
                        "enabled": start_enabled,
                        "startTime": start_time,
                        "daysOfTheWeek": start_days or ["Tuesday", "Wednesday"],
                    },
                    {
                        "settingId": 2,
                        "enabled": finish_enabled,
                        "startTime": finish_time,
                        "daysOfTheWeek": finish_days or ["Tuesday", "Wednesday", "Friday"],
                    },
                ]
            }
        }
    }


class ChargeCalendarTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_weekly_events_on_days_enabled_for_both_schedules(self) -> None:
        timezone = ZoneInfo("Australia/Melbourne")
        hass = SimpleNamespace(config=SimpleNamespace(time_zone="Australia/Melbourne"))
        coordinator = SimpleNamespace(
            entry=SimpleNamespace(entry_id="test-entry"),
            data=SimpleNamespace(electric_status=_electric_status()),
        )
        calendar = _calendar.LexusAUChargeCalendar(coordinator)
        calendar.hass = hass

        events = await calendar.async_get_events(
            hass,
            datetime(2026, 12, 7, tzinfo=timezone),
            datetime(2026, 12, 14, tzinfo=timezone),
        )

        self.assertEqual(
            [event.start.date().isoformat() for event in events],
            ["2026-12-08", "2026-12-09"],
        )
        self.assertEqual(events[0].start.strftime("%H:%M"), "11:05")
        self.assertEqual(events[0].end.strftime("%H:%M"), "14:00")
        self.assertEqual(events[0].summary, "EV charge (start at 11:05, finish by 14:00)")
        self.assertEqual(events[0].start.tzinfo, timezone)

        coordinator.data.electric_status = _electric_status(
            start_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            finish_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        )
        self.assertIsNotNone(calendar.event)

    async def test_skips_disabled_or_unpaired_charge_windows(self) -> None:
        timezone = ZoneInfo("Australia/Melbourne")
        hass = SimpleNamespace(config=SimpleNamespace(time_zone="Australia/Melbourne"))
        coordinator = SimpleNamespace(
            entry=SimpleNamespace(entry_id="test-entry"),
            data=SimpleNamespace(
                electric_status=_electric_status(
                    start_enabled=False,
                    start_days=["Tuesday"],
                    finish_days=["Tuesday"],
                )
            ),
        )
        calendar = _calendar.LexusAUChargeCalendar(coordinator)
        calendar.hass = hass

        disabled_events = await calendar.async_get_events(
            hass,
            datetime(2026, 12, 8, tzinfo=timezone),
            datetime(2026, 12, 9, tzinfo=timezone),
        )
        coordinator.data.electric_status = _electric_status(
            start_days=["Tuesday"],
            finish_days=["Tuesday"],
            start_time="14:00",
            finish_time="11:05",
        )
        reversed_events = await calendar.async_get_events(
            hass,
            datetime(2026, 12, 8, tzinfo=timezone),
            datetime(2026, 12, 9, tzinfo=timezone),
        )

        self.assertEqual(disabled_events, [])
        self.assertEqual(reversed_events, [])
