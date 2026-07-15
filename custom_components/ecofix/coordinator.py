"""Data coordinator for the Ecofix integration."""

from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import EcofixApi, EcofixApiError, EcofixAuthError
from .const import (
    CONF_GSRN,
    CONF_PROJECT_ID,
    CONF_PROJECT_REFERENCE,
    DOMAIN,
    UPDATE_INTERVAL,
)
from .models import (
    EcofixPriceData,
    EcofixProject,
    MeterData,
    PeakPowerPoint,
    PricePoint,
    deduplicate_points,
    local_midnight_utc,
)

_LOGGER = logging.getLogger(__name__)

_METER_LOOKBACK_DAYS = 7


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
        self._peak_power: tuple[PeakPowerPoint, ...] = ()
        self._peak_refresh_day: date | None = None

    async def _async_setup(self) -> None:
        """Validate the session and refresh non-secret project metadata."""
        try:
            await self.api.async_validate_sign_in()
            projects = await self.api.async_get_projects()
        except EcofixAuthError as err:
            raise ConfigEntryAuthFailed("Ecofix authentication expired") from err
        except EcofixApiError as err:
            raise UpdateFailed("Unable to validate the Ecofix session") from err

        self.project = next(
            (project for project in projects if project.project_id == self.project_id),
            None,
        )
        if self.project is None:
            raise UpdateFailed("The configured Ecofix project is no longer available")

    async def _async_get_latest_meter_data(self, today: date) -> MeterData | None:
        """Return the newest completed Ecofix meter day available."""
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
                _LOGGER.debug(
                    "Ecofix meter data for %s are not available yet: %s", day, err
                )
                continue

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

        personal_today, personal_tomorrow = await asyncio.gather(
            self.api.async_get_prices(today_start, gsrn=self.gsrn),
            self.api.async_get_prices(tomorrow_start, gsrn=self.gsrn),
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
        if isinstance(personal_today, Exception):
            raise UpdateFailed(
                "Unable to fetch today's personal Ecofix prices"
            ) from personal_today
        if not personal_today:
            raise UpdateFailed("Ecofix returned no personal prices for today")

        personal_points: list[PricePoint] = list(personal_today)
        if isinstance(personal_tomorrow, Exception):
            _LOGGER.debug("Tomorrow's personal Ecofix prices are not available yet")
        else:
            personal_points.extend(personal_tomorrow)

        public_results = await asyncio.gather(
            self.api.async_get_prices(today_start),
            self.api.async_get_prices(tomorrow_start),
            return_exceptions=True,
        )
        public_points: list[PricePoint] = []
        for result in public_results:
            if isinstance(result, Exception):
                _LOGGER.debug("Optional public Ecofix prices are unavailable")
                continue
            public_points.extend(result)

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

        meter_latest_day = None
        if isinstance(meter_result, Exception):
            _LOGGER.debug(
                "Optional Ecofix meter data are unavailable: %s", meter_result
            )
        else:
            meter_latest_day = meter_result

        monthly_cost = None
        if isinstance(monthly_cost_result, Exception):
            _LOGGER.debug(
                "Optional Ecofix monthly costs are unavailable: %s",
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
                _LOGGER.debug("Optional Ecofix peak power is unavailable: %s", err)
            else:
                self._peak_power = peak_power
                self._peak_refresh_day = today

        return EcofixPriceData(
            personal=deduplicate_points(personal_points),
            public=deduplicate_points(public_points),
            meter_latest_day=meter_latest_day,
            monthly_cost=monthly_cost,
            peak_power=self._peak_power,
        )
