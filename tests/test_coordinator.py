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
    components = types.ModuleType("homeassistant.components")
    persistent_notification = types.ModuleType(
        "homeassistant.components.persistent_notification"
    )
    config_entries = types.ModuleType("homeassistant.config_entries")
    core = types.ModuleType("homeassistant.core")
    exceptions = types.ModuleType("homeassistant.exceptions")
    helpers = types.ModuleType("homeassistant.helpers")
    storage = types.ModuleType("homeassistant.helpers.storage")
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

    class Store:
        """In-memory stand-in for Home Assistant storage."""

        @classmethod
        def __class_getitem__(cls, _item: object) -> type[Store]:
            return cls

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.data: dict[str, str] | None = None

        async def async_load(self) -> dict[str, str] | None:
            return self.data

        async def async_save(self, data: dict[str, str]) -> None:
            self.data = data

    persistent_notification.created = []
    persistent_notification.dismissed = []

    def async_create(
        _hass: object,
        message: str,
        title: str | None = None,
        notification_id: str | None = None,
    ) -> None:
        persistent_notification.created.append((message, title, notification_id))

    def async_dismiss(_hass: object, notification_id: str) -> None:
        persistent_notification.dismissed.append(notification_id)

    persistent_notification.async_create = async_create
    persistent_notification.async_dismiss = async_dismiss
    storage.Store = Store

    config_entries.ConfigEntry = ConfigEntry
    core.HomeAssistant = HomeAssistant
    core.callback = lambda function: function
    exceptions.ConfigEntryAuthFailed = ConfigEntryAuthFailed
    update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator
    update_coordinator.UpdateFailed = UpdateFailed
    dt_util.now = lambda: FIXED_NOW
    util.dt = dt_util

    modules = {
        "homeassistant": homeassistant,
        "homeassistant.components": components,
        "homeassistant.components.persistent_notification": persistent_notification,
        "homeassistant.config_entries": config_entries,
        "homeassistant.core": core,
        "homeassistant.exceptions": exceptions,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.storage": storage,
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
notification_module = importlib.import_module("custom_components.ecofix.notifications")

ConfigEntryAuthFailed = sys.modules["homeassistant.exceptions"].ConfigEntryAuthFailed
EcofixApiError = sys.modules["custom_components.ecofix.api"].EcofixApiError
EcofixAuthError = sys.modules["custom_components.ecofix.api"].EcofixAuthError
EcofixCoordinator = coordinator_module.EcofixCoordinator
EcofixPriceData = models.EcofixPriceData
EcofixProject = models.EcofixProject
PeakPowerPoint = models.PeakPowerPoint
PricePoint = models.PricePoint
consumption_price_formula = models.consumption_price_formula
contract_formula_fallback_points = models.contract_formula_fallback_points
effective_personal_points = models.effective_personal_points
is_contract_formula_point = models.is_contract_formula_point
EcofixFallbackNotifier = notification_module.EcofixFallbackNotifier
persistent_notification = sys.modules[
    "homeassistant.components.persistent_notification"
]


def _point(day: int, price: str) -> PricePoint:
    return PricePoint(
        start=datetime(2026, 8, day, 10, tzinfo=UTC),
        price=Decimal(price),
    )


def _coordinator(
    api: object, *, metadata: dict[str, object] | None = None
) -> EcofixCoordinator:
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="Europe/Brussels"))
    data: dict[str, object] = {
        "gsrn": "541000000000000000",
        "project_id": 1,
        "project_reference": "project",
    }
    if metadata is not None:
        data.update(metadata)
    entry = SimpleNamespace(entry_id="entry", data=data)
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


class ContractFormulaTests(unittest.TestCase):
    def _motion_project(self, *, start_month: int = 2) -> EcofixProject:
        return EcofixProject(
            project_id=1,
            reference="project",
            gsrn="541000000000000000",
            product_name="Motion",
            address="Test",
            status="activated",
            is_dynamic=True,
            start=datetime(2026, start_month, 8, 23, tzinfo=UTC),
            rate_card_group_id=42,
            rate_card_id=84,
            electricity_type="EL_MOTION_NOTONL",
            region="flanders",
        )

    def test_verified_motion_formula_is_normalized_to_eur_per_kwh(self) -> None:
        formula = consumption_price_formula(self._motion_project())

        self.assertIsNotNone(formula)
        assert formula is not None
        self.assertEqual(formula.apply(Decimal("0.05")), Decimal("0.08164120"))
        self.assertEqual(formula.rate_card_group_id, 42)

    def test_unknown_contract_or_unverified_cohort_does_not_guess(self) -> None:
        online = self._motion_project()
        online = EcofixProject(
            **{
                field: getattr(online, field)
                for field in online.__dataclass_fields__
                if field != "electricity_type"
            },
            electricity_type="EL_MOTION_ONL",
        )

        self.assertIsNone(consumption_price_formula(online))
        self.assertIsNone(
            consumption_price_formula(self._motion_project(start_month=9))
        )

    def test_api_prices_override_formula_points(self) -> None:
        formula = consumption_price_formula(self._motion_project())
        assert formula is not None
        api_point = _point(8, "0.20")
        data = EcofixPriceData(
            personal=(api_point,),
            public=(_point(8, "0.05"), _point(9, "0.06")),
            contract_formula=formula,
        )

        effective = effective_personal_points(data)

        self.assertEqual(effective[0], api_point)
        self.assertEqual(effective[1].price, Decimal("0.09224120"))
        self.assertFalse(is_contract_formula_point(data, effective[0]))
        self.assertTrue(is_contract_formula_point(data, effective[1]))
        self.assertEqual(contract_formula_fallback_points(data), (effective[1],))

    def test_project_parser_retains_formula_selection_metadata(self) -> None:
        project = EcofixProject.from_dict(
            {
                "id": 1,
                "reference": "project",
                "connectionpointGsrns": "541000000000000000",
                "projectStatus": "activated",
                "isDynamic": True,
                "startDate": "2026-02-08T23:00:00.000Z",
                "rateCardGroupId": 42,
                "rateCardId": 84,
                "typeElectricity": "EL_MOTION_NOTONL",
                "capabilities": ["flanders"],
            }
        )

        self.assertIsNotNone(project)
        assert project is not None
        self.assertEqual(project.electricity_type, "EL_MOTION_NOTONL")
        self.assertEqual(project.region, "flanders")
        self.assertEqual(project.rate_card_id, 84)
        self.assertIsNotNone(consumption_price_formula(project))


class FallbackNotificationTests(unittest.IsolatedAsyncioTestCase):
    """Verify once-daily, user-controlled fallback notifications."""

    def setUp(self) -> None:
        persistent_notification.created.clear()
        persistent_notification.dismissed.clear()
        notification_module.dt_util.now = lambda: FIXED_NOW

    @staticmethod
    def _fallback_data() -> EcofixPriceData:
        formula = models.ConsumptionPriceFormula(
            contract_code="EL_MOTION_NOTONL",
            region="flanders",
            market_multiplier=Decimal("1.0000"),
            supplier_offset=Decimal("0.011020"),
            green_energy_contribution=Decimal("0.0160"),
            vat_multiplier=Decimal("1.06"),
            verification_period="2026-01..2026-08",
            rate_card_group_id=42,
        )
        return EcofixPriceData(
            personal=(_point(8, "0.20"),),
            public=(_point(8, "0.05"), _point(9, "0.06")),
            contract_formula=formula,
        )

    async def test_notifies_once_per_day_and_switch_disables_it(self) -> None:
        entry = SimpleNamespace(entry_id="entry", options={})
        coordinator = SimpleNamespace(
            data=self._fallback_data(),
            timezone=coordinator_module.ZoneInfo("Europe/Brussels"),
        )
        notifier = EcofixFallbackNotifier(object(), entry, coordinator)

        await notifier.async_check()
        await notifier.async_check()

        self.assertEqual(len(persistent_notification.created), 1)
        self.assertIn("1 of 2", persistent_notification.created[0][0])
        self.assertEqual(
            notifier._store.data,
            {"last_notified_date": "2026-08-08"},
        )

        notification_module.dt_util.now = lambda: datetime(2026, 8, 9, 12, tzinfo=UTC)
        await notifier.async_check()
        self.assertEqual(len(persistent_notification.created), 2)

        entry.options["fallback_notifications"] = False
        await notifier.async_check()
        self.assertEqual(
            persistent_notification.dismissed[-1],
            "ecofix_fallback_entry",
        )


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

    async def test_formula_fallback_survives_personal_api_failure(self) -> None:
        coordinator = _coordinator(PartialFailureApi())
        coordinator.contract_formula = models.ConsumptionPriceFormula(
            contract_code="EL_MOTION_NOTONL",
            region="flanders",
            market_multiplier=Decimal("1.0000"),
            supplier_offset=Decimal("0.011020"),
            green_energy_contribution=Decimal("0.0160"),
            vat_multiplier=Decimal("1.06"),
            verification_period="2026-01..2026-08",
            rate_card_group_id=42,
        )

        with self.assertLogs(coordinator_module._LOGGER, level="WARNING"):
            data = await coordinator._async_update_data()

        effective = effective_personal_points(data)
        self.assertEqual(data.personal, ())
        self.assertEqual(len(effective), 1)
        self.assertEqual(effective[0].price, Decimal("0.11344120"))
        self.assertTrue(is_contract_formula_point(data, effective[0]))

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

        coordinator = _coordinator(
            SetupFailureApi(),
            metadata={
                "electricity_type": "EL_MOTION_NOTONL",
                "product_name": "Motion",
                "project_start": "2026-02-08T23:00:00+00:00",
                "rate_card_group_id": 42,
                "rate_card_id": 84,
                "region": "flanders",
            },
        )
        with self.assertLogs(coordinator_module._LOGGER, level="WARNING") as logs:
            await coordinator._async_setup()

        self.assertTrue(any("validation HTTP 500" in line for line in logs.output))
        self.assertTrue(any("projects HTTP 500" in line for line in logs.output))
        self.assertIsNotNone(coordinator.contract_formula)

    async def test_authentication_failure_still_requests_reauthentication(self) -> None:
        class AuthFailureApi:
            async def async_validate_sign_in(self) -> None:
                raise EcofixAuthError("expired")

        coordinator = _coordinator(AuthFailureApi())
        with self.assertRaises(ConfigEntryAuthFailed):
            await coordinator._async_setup()


if __name__ == "__main__":
    unittest.main()
