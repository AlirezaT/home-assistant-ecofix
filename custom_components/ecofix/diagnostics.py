"""Privacy-safe diagnostics for Ecofix."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_AUTH_TOKEN,
    CONF_EMAIL,
    CONF_GSRN,
    CONF_PROJECT_ID,
    CONF_PROJECT_REFERENCE,
    CONF_USER_ID,
)

TO_REDACT = {
    CONF_AUTH_TOKEN,
    CONF_EMAIL,
    CONF_GSRN,
    CONF_PROJECT_ID,
    CONF_PROJECT_REFERENCE,
    CONF_USER_ID,
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return counts and freshness metadata without account or price data."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "personal_price_count": len(data.personal) if data else 0,
        "public_price_count": len(data.public) if data else 0,
        "latest_day_meter_data_available": bool(data and data.meter_latest_day),
        "latest_day_meter_data_estimated": (
            data.meter_latest_day.is_estimated
            if data and data.meter_latest_day
            else None
        ),
        "monthly_cost_available": bool(data and data.monthly_cost),
        "peak_power_count": len(data.peak_power) if data else 0,
        "timezone": hass.config.time_zone,
    }
