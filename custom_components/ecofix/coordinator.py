"""Data coordinator for the Ecofix integration."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import EcofixApi, EcofixApiError, EcofixAuthError
from .const import (
    CONF_ELECTRICITY_TYPE,
    CONF_GSRN,
    CONF_PRODUCT_NAME,
    CONF_PROJECT_ID,
    CONF_PROJECT_REFERENCE,
    CONF_PROJECT_START,
    CONF_RATE_CARD_GROUP_ID,
    CONF_RATE_CARD_ID,
    CONF_REGION,
    DOMAIN,
    UPDATE_INTERVAL,
)
from .models import (
    ConsumptionPriceFormula,
    EcofixPriceData,
    EcofixProject,
    MeterData,
    PeakPowerPoint,
    PricePoint,
    consumption_price_formula,
    deduplicate_points,
    local_midnight_utc,
    points_for_local_day,
)

_LOGGER = logging.getLogger(__name__)

_METER_LOOKBACK_DAYS = 7


def _optional_int(value: object) -> int | None:
    """Return an integer config value when one was saved."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _saved_contract_formula(entry: ConfigEntry) -> ConsumptionPriceFormula | None:
    """Build a formula from saved non-secret project metadata when possible."""
    raw_start = entry.data.get(CONF_PROJECT_START)
    if not raw_start:
        return None
    try:
        start = datetime.fromisoformat(str(raw_start).replace("Z", "+00:00"))
    except ValueError:
        return None
    if start.tzinfo is None:
        return None

    return consumption_price_formula(
        EcofixProject(
            project_id=int(entry.data[CONF_PROJECT_ID]),
            reference=str(entry.data[CONF_PROJECT_REFERENCE]),
            gsrn=str(entry.data[CONF_GSRN]),
            product_name=str(entry.data.get(CONF_PRODUCT_NAME, "Ecofix")),
            address="",
            status="activated",
            is_dynamic=True,
            start=start.astimezone(UTC),
            rate_card_group_id=_optional_int(entry.data.get(CONF_RATE_CARD_GROUP_ID)),
            rate_card_id=_optional_int(entry.data.get(CONF_RATE_CARD_ID)),
            electricity_type=str(entry.data.get(CONF_ELECTRICITY_TYPE, "")),
            region=str(entry.data.get(CONF_REGION, "")),
        )
    )


def _project_formula_metadata(project: EcofixProject) -> dict[str, object]:
    """Return the non-secret contract fields needed for future fallback."""
    return {
        CONF_ELECTRICITY_TYPE: project.electricity_type,
        CONF_PROJECT_START: project.start.isoformat() if project.start else None,
        CONF_RATE_CARD_ID: project.rate_card_id,
        CONF_RATE_CARD_GROUP_ID: project.rate_card_group_id,
        CONF_REGION: project.region,
    }


class EcofixCoordinator(DataUpdateCoordinator[EcofixPriceData]):
    """Fetch and share personal and public Ecofix price forecasts."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: EcofixApi,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=UPDATE_INTERVAL,
            always_update=False,
        )
        self.entry = entry
        self.api = api
        self.gsrn = str(entry.data[CONF_GSRN])
        self.project_id = int(entry.data[CONF_PROJECT_ID])
        self.project_reference = str(entry.data[CONF_PROJECT_REFERENCE])
        self.timezone = ZoneInfo(hass.config.time_zone)
        self.project: EcofixProject | None = None
        self.contract_formula: ConsumptionPriceFormula | None = _saved_contract_formula(
            entry
        )
        self._peak_power: tuple[PeakPowerPoint, ...] = ()
        self._peak_refresh_day: date | None = None

    async def _async_setup(self) -> None:
        """Validate the session and refresh non-secret project metadata."""
        try:
            await self.api.async_validate_sign_in()
        except EcofixAuthError as err:
            raise ConfigEntryAuthFailed("Ecofix authentication expired") from err
        except EcofixApiError as err:
            _LOGGER.warning(
                "Unable to validate the Ecofix session; continuing with the saved "
                "session and project: %s",
                err,
            )

        try:
            projects = await self.api.async_get_projects()
        except EcofixAuthError as err:
            raise ConfigEntryAuthFailed("Ecofix authentication expired") from err
        except EcofixApiError as err:
            _LOGGER.warning(
                "Unable to refresh Ecofix project metadata; continuing with the "
                "saved project: %s",
                err,
            )
            return

        self.project = next(
            (project for project in projects if project.project_id == self.project_id),
            None,
        )
        if self.project is None:
            raise UpdateFailed("The configured Ecofix project is no longer available")
        self.contract_formula = consumption_price_formula(self.project)
        metadata = _project_formula_metadata(self.project)
        if any(self.entry.data.get(key) != value for key, value in metadata.items()):
            self.hass.config_entries.async_update_entry(
                self.entry,
                data={**self.entry.data, **metadata},
            )

    def _points_or_cached(
        self,
        result: object,
        *,
        source: str,
        day: date,
        previous: tuple[PricePoint, ...],
        expected_empty: bool = False,
    ) -> tuple[PricePoint, ...]:
        """Return fresh day prices, retaining cached points on source failure."""
        cached = points_for_local_day(previous, day, self.timezone)
        if isinstance(result, Exception):
            _LOGGER.warning(
                "%s Ecofix prices for %s are unavailable; keeping %d cached points: %s",
                source,
                day,
                len(cached),
                result,
            )
            return cached

        if not isinstance(result, tuple):
            _LOGGER.warning(
                "Ecofix returned an invalid %s price result for %s; keeping %d "
                "cached points",
                source.lower(),
                day,
                len(cached),
            )
            return cached

        if result:
            return result

        log = _LOGGER.debug if expected_empty else _LOGGER.warning
        log(
            "Ecofix returned no %s prices for %s; keeping %d cached points",
            source.lower(),
            day,
            len(cached),
        )
        return cached

    async def _async_get_latest_meter_data(self, today: date) -> MeterData | None:
        """Return the newest completed Ecofix meter day available."""
        last_error: EcofixApiError | None = None
        received_response = False
        for days_ago in range(1, _METER_LOOKBACK_DAYS + 1):
            day = today - timedelta(days=days_ago)
            period_start = local_midnight_utc(day, self.timezone)
            period_end = local_midnight_utc(day + timedelta(days=1), self.timezone)
            try:
                meter_data = await self.api.async_get_meter_data(
                    period_start,
                    period_end,
                    gsrn=self.gsrn,
                    project_id=self.project_id,
                )
            except EcofixAuthError:
                raise
            except EcofixApiError as err:
                last_error = err
                _LOGGER.debug(
                    "Ecofix meter data for %s are not available yet: %s", day, err
                )
                continue

            received_response = True
            if (
                meter_data.cost_values
                or meter_data.consumption.values
                or meter_data.injection.values
                or meter_data.consumption.total
                or meter_data.injection.total
                or meter_data.consumption.price
                or meter_data.injection.price
            ):
                return meter_data
            _LOGGER.debug("Ecofix returned empty meter data for %s", day)

        if not received_response and last_error is not None:
            raise last_error
        return None

    async def _async_update_data(self) -> EcofixPriceData:
        """Fetch the current and following local calendar day."""
        today = dt_util.now().astimezone(self.timezone).date()
        tomorrow = today + timedelta(days=1)
        today_start = local_midnight_utc(today, self.timezone)
        tomorrow_start = local_midnight_utc(tomorrow, self.timezone)

        month_start_day = today.replace(day=1)
        next_month_day = (
            date(today.year + 1, 1, 1)
            if today.month == 12
            else date(today.year, today.month + 1, 1)
        )
        month_start = local_midnight_utc(month_start_day, self.timezone)
        next_month_start = local_midnight_utc(next_month_day, self.timezone)
        # Ask for the 12 completed calendar months preceding the current month.
        # Ecofix can return delivery-point history from before the current
        # contract project, so this intentionally does not clamp to project.start.
        peak_start = local_midnight_utc(
            date(today.year - 1, today.month, 1), self.timezone
        )

        (
            personal_today,
            personal_tomorrow,
            public_today,
            public_tomorrow,
        ) = await asyncio.gather(
            self.api.async_get_prices(today_start, gsrn=self.gsrn),
            self.api.async_get_prices(tomorrow_start, gsrn=self.gsrn),
            self.api.async_get_prices(today_start),
            self.api.async_get_prices(tomorrow_start),
            return_exceptions=True,
        )

        if isinstance(personal_today, EcofixAuthError) or isinstance(
            personal_tomorrow, EcofixAuthError
        ):
            raise ConfigEntryAuthFailed("Ecofix authentication expired") from (
                personal_today
                if isinstance(personal_today, EcofixAuthError)
                else personal_tomorrow
            )

        previous = self.data
        previous_personal = previous.personal if previous else ()
        previous_public = previous.public if previous else ()
        personal_points = [
            *self._points_or_cached(
                personal_today,
                source="Personal",
                day=today,
                previous=previous_personal,
            ),
            *self._points_or_cached(
                personal_tomorrow,
                source="Personal",
                day=tomorrow,
                previous=previous_personal,
                expected_empty=True,
            ),
        ]
        public_points = [
            *self._points_or_cached(
                public_today,
                source="Public",
                day=today,
                previous=previous_public,
            ),
            *self._points_or_cached(
                public_tomorrow,
                source="Public",
                day=tomorrow,
                previous=previous_public,
                expected_empty=True,
            ),
        ]

        meter_result, monthly_cost_result = await asyncio.gather(
            self._async_get_latest_meter_data(today),
            self.api.async_get_monthly_cost_info(
                month_start,
                today_start,
                next_month_start,
                gsrn=self.gsrn,
                project_id=self.project_id,
                project_reference=self.project_reference,
            ),
            return_exceptions=True,
        )
        for result in (meter_result, monthly_cost_result):
            if isinstance(result, EcofixAuthError):
                raise ConfigEntryAuthFailed("Ecofix authentication expired") from result

        meter_latest_day = previous.meter_latest_day if previous else None
        if isinstance(meter_result, Exception):
            _LOGGER.warning(
                "Optional Ecofix meter data are unavailable; keeping cached data: %s",
                meter_result,
            )
        elif meter_result is not None:
            meter_latest_day = meter_result

        monthly_cost = previous.monthly_cost if previous else None
        if isinstance(monthly_cost_result, Exception):
            _LOGGER.warning(
                "Optional Ecofix monthly costs are unavailable; keeping cached "
                "data: %s",
                monthly_cost_result,
            )
        else:
            monthly_cost = monthly_cost_result

        if self._peak_refresh_day != today:
            try:
                peak_power = await self.api.async_get_peak_power(
                    peak_start,
                    next_month_start,
                    gsrn=self.gsrn,
                    project_id=self.project_id,
                )
            except EcofixAuthError as err:
                raise ConfigEntryAuthFailed("Ecofix authentication expired") from err
            except EcofixApiError as err:
                _LOGGER.warning(
                    "Optional Ecofix peak power is unavailable; keeping cached "
                    "data: %s",
                    err,
                )
            else:
                self._peak_power = peak_power
                self._peak_refresh_day = today

        return EcofixPriceData(
            personal=deduplicate_points(personal_points),
            public=deduplicate_points(public_points),
            meter_latest_day=meter_latest_day,
            monthly_cost=monthly_cost,
            peak_power=self._peak_power,
            contract_formula=self.contract_formula,
        )
