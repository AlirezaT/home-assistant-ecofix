"""Focused resilience tests for the Ecofix coordinator."""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
FIXED_NOW = datetime(2026, 8, 8, 12, tzinfo=UTC)


def _install_import_stubs() -> None:
    """Install the small Home Assistant surface used by the coordinator."""
    homeassistant = types.ModuleType("homeassistant")
    config_entries = types.ModuleType("homeassistant.config_entries")
    core = types.ModuleType("homeassistant.core")
    exceptions = types.ModuleType("homeassistant.exceptions")
    helpers = types.ModuleType("homeassistant.helpers")
    update_coordinator = types.ModuleType("homeassistant.helpers.update_coordinator")
    util = types.ModuleType("homeassistant.util")
    dt_util = types.ModuleType("homeassistant.util.dt")

    class ConfigEntry:
        """Runtime-only ConfigEntry stand-in."""

    class HomeAssistant:
        """Runtime-only HomeAssistant stand-in."""

    class ConfigEntryAuthFailed(Exception):
        """Match Home Assistant's reauthentication signal."""

    class UpdateFailed(Exception):
        """Match Home Assistant's coordinator failure signal."""

    class DataUpdateCoordinator:
        """Provide the state initialized by the real coordinator base class."""

        @classmethod
        def __class_getitem__(cls, _item: object) -> type[DataUpdateCoordinator]:
            return cls

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.data = None

    config_entries.ConfigEntry = ConfigEntry
    core.HomeAssistant = HomeAssistant
    exceptions.ConfigEntryAuthFailed = ConfigEntryAuthFailed
    update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator
    update_coordinator.UpdateFailed = UpdateFailed
    dt_util.now = lambda: FIXED_NOW
    util.dt = dt_util

    modules = {
        "homeassistant": homeassistant,
        "homeassistant.config_entries": config_entries,
        "homeassistant.core": core,
        "homeassistant.exceptions": exceptions,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.update_coordinator": update_coordinator,
        "homeassistant.util": util,
        "homeassistant.util.dt": dt_util,
    }
    sys.modules.update(modules)

    custom_components = types.ModuleType("custom_components")
    custom_components.__path__ = [str(REPOSITORY_ROOT / "custom_components")]
    ecofix = types.ModuleType("custom_components.ecofix")
    ecofix.__path__ = [str(REPOSITORY_ROOT / "custom_components" / "ecofix")]
    sys.modules["custom_components"] = custom_components
    sys.modules["custom_components.ecofix"] = ecofix

    api = types.ModuleType("custom_components.ecofix.api")

    class EcofixApiError(Exception):
        """Base fake Ecofix API error."""

    class EcofixAuthError(EcofixApiError):
        """Fake authentication error."""

    class EcofixApi:
        """Type-only API stand-in."""

    api.EcofixApi = EcofixApi
    api.EcofixApiError = EcofixApiError
    api.EcofixAuthError = EcofixAuthError
    sys.modules["custom_components.ecofix.api"] = api


_install_import_stubs()
coordinator_module = importlib.import_module("custom_components.ecofix.coordinator")
models = importlib.import_module("custom_components.ecofix.models")

ConfigEntryAuthFailed = sys.modules[
    "homeassistant.exceptions"
].ConfigEntryAuthFailed
EcofixApiError = sys.modules["custom_components.ecofix.api"].EcofixApiError
EcofixAuthError = sys.modules["custom_components.ecofix.api"].EcofixAuthError
EcofixCoordinator = coordinator_module.EcofixCoordinator
EcofixPriceData = models.EcofixPriceData
PeakPowerPoint = models.PeakPowerPoint
PricePoint = models.PricePoint


def _point(day: int, price: str) -> PricePoint:
    return PricePoint(
        start=datetime(2026, 8, day, 10, tzinfo=UTC),
        price=Decimal(price),
    )


def _coordinator(api: object) -> EcofixCoordinator:
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="Europe/Brussels"))
    entry = SimpleNamespace(
        entry_id="entry",
        data={
            "gsrn": "541000000000000000",
            "project_id": 1,
            "project_reference": "project",
        },
    )
    return EcofixCoordinator(hass, entry, api)


class PartialFailureApi:
    """Return one public price while every other data source fails."""

    async def async_get_prices(
        self, day_start: datetime, *, gsrn: str | None = None
    ) -> tuple[PricePoint, ...]:
        local_day = day_start.astimezone(
            coordinator_module.ZoneInfo("Europe/Brussels")
        ).date()
        if gsrn is not None:
            raise EcofixApiError("personal price endpoint returned HTTP 500")
        if local_day == date(2026, 8, 8):
            return (_point(8, "0.08"),)
        raise EcofixApiError("public price endpoint returned HTTP 503")

    async def async_get_meter_data(self, *_args: object, **_kwargs: object) -> object:
        raise EcofixApiError("meter endpoint returned HTTP 500")

    async def async_get_monthly_cost_info(
        self, *_args: object, **_kwargs: object
    ) -> object:
        raise EcofixApiError("monthly cost endpoint returned HTTP 500")

    async def async_get_peak_power(
        self, *_args: object, **_kwargs: object
    ) -> tuple[PeakPowerPoint, ...]:
        raise EcofixApiError("peak endpoint returned HTTP 500")


class CoordinatorResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def test_partial_failures_do_not_block_first_refresh(self) -> None:
        coordinator = _coordinator(PartialFailureApi())

        with self.assertLogs(coordinator_module._LOGGER, level="WARNING") as logs:
            data = await coordinator._async_update_data()

        self.assertEqual(data.personal, ())
        self.assertEqual(data.public, (_point(8, "0.08"),))
        self.assertIsNone(data.meter_latest_day)
        self.assertIsNone(data.monthly_cost)
        self.assertEqual(data.peak_power, ())
        expected_errors = (
            "personal price endpoint returned HTTP 500",
            "meter endpoint returned HTTP 500",
            "monthly cost endpoint returned HTTP 500",
            "peak endpoint returned HTTP 500",
        )
        for error in expected_errors:
            with self.subTest(error=error):
                self.assertTrue(
                    any(error in line for line in logs.output),
                    f"Expected warning containing {error!r}",
                )

    async def test_failed_price_source_keeps_only_relevant_cached_day(self) -> None:
        coordinator = _coordinator(PartialFailureApi())
        today = _point(8, "0.21")
        tomorrow = _point(9, "0.22")

        with self.assertLogs(coordinator_module._LOGGER, level="WARNING"):
            result = coordinator._points_or_cached(
                EcofixApiError("HTTP 500"),
                source="Personal",
                day=date(2026, 8, 8),
                previous=(today, tomorrow),
            )

        self.assertEqual(result, (today,))

    async def test_optional_values_are_retained_after_refresh_failure(self) -> None:
        coordinator = _coordinator(PartialFailureApi())
        meter = object()
        monthly_cost = object()
        peak = PeakPowerPoint(
            start=datetime(2026, 7, 1, tzinfo=UTC),
            end=datetime(2026, 8, 1, tzinfo=UTC),
            quantity=Decimal("2.5"),
            peak_type="PeakPower",
        )
        coordinator.data = EcofixPriceData(
            personal=(_point(8, "0.21"), _point(9, "0.22")),
            public=(_point(8, "0.08"), _point(9, "0.09")),
            meter_latest_day=meter,
            monthly_cost=monthly_cost,
            peak_power=(peak,),
        )
        coordinator._peak_power = (peak,)

        with self.assertLogs(coordinator_module._LOGGER, level="WARNING"):
            data = await coordinator._async_update_data()

        self.assertEqual(data.personal, coordinator.data.personal)
        self.assertEqual(data.public, (_point(8, "0.08"), _point(9, "0.09")))
        self.assertIs(data.meter_latest_day, meter)
        self.assertIs(data.monthly_cost, monthly_cost)
        self.assertEqual(data.peak_power, (peak,))

    async def test_setup_transport_failures_use_saved_metadata(self) -> None:
        class SetupFailureApi:
            async def async_validate_sign_in(self) -> None:
                raise EcofixApiError("validation HTTP 500")

            async def async_get_projects(self) -> tuple[object, ...]:
                raise EcofixApiError("projects HTTP 500")

        coordinator = _coordinator(SetupFailureApi())
        with self.assertLogs(coordinator_module._LOGGER, level="WARNING") as logs:
            await coordinator._async_setup()

        self.assertTrue(any("validation HTTP 500" in line for line in logs.output))
        self.assertTrue(any("projects HTTP 500" in line for line in logs.output))

    async def test_authentication_failure_still_requests_reauthentication(self) -> None:
        class AuthFailureApi:
            async def async_validate_sign_in(self) -> None:
                raise EcofixAuthError("expired")

        coordinator = _coordinator(AuthFailureApi())
        with self.assertRaises(ConfigEntryAuthFailed):
            await coordinator._async_setup()


if __name__ == "__main__":
    unittest.main()
