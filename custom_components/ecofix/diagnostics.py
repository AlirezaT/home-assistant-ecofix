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
from .models import (
    contract_formula_fallback_points,
    effective_personal_points,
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
    effective_prices = effective_personal_points(data) if data else ()
    fallback_count = len(contract_formula_fallback_points(data)) if data else 0
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "personal_price_count": len(data.personal) if data else 0,
        "effective_personal_price_count": len(effective_prices),
        "contract_formula_fallback_count": fallback_count,
        "contract_formula_available": bool(data and data.contract_formula),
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
