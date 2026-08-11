"""Ecofix Home Assistant integration."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_change

from .api import EcofixApi
from .const import (
    CONF_AUTH_TOKEN,
    CONF_GSRN,
    DOMAIN,
    STATISTIC_SENSOR_KEYS,
)
from .coordinator import EcofixCoordinator
from .notifications import EcofixFallbackNotifier

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH]

type EcofixConfigEntry = ConfigEntry[EcofixCoordinator]


async def async_migrate_entry(hass: HomeAssistant, entry: EcofixConfigEntry) -> bool:
    """Migrate v0.1 entries and disable noisy statistical sensors once."""
    if entry.version > 2:
        return False

    if entry.version == 1:
        entity_registry = er.async_get(hass)
        gsrn = str(entry.data[CONF_GSRN])
        for key in STATISTIC_SENSOR_KEYS:
            entity_id = entity_registry.async_get_entity_id(
                SENSOR_DOMAIN,
                DOMAIN,
                f"{gsrn}_{key}",
            )
            if (
                entity_id
                and (registered := entity_registry.async_get(entity_id))
                and registered.disabled_by is None
            ):
                entity_registry.async_update_entity(
                    entity_id,
                    disabled_by=er.RegistryEntryDisabler.INTEGRATION,
                )

        hass.config_entries.async_update_entry(entry, version=2)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: EcofixConfigEntry) -> bool:
    """Set up Ecofix from a config entry."""
    api = EcofixApi(
        async_get_clientsession(hass),
        auth_token=str(entry.data[CONF_AUTH_TOKEN]),
    )
    coordinator = EcofixCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    notifier = EcofixFallbackNotifier(hass, entry, coordinator)
    entry.async_on_unload(coordinator.async_add_listener(notifier.schedule_check))
    notifier.schedule_check()

    @callback
    def _handle_quarter_boundary(now: datetime) -> None:
        """Update clock-derived sensor values without unnecessary API calls."""
        coordinator.async_update_listeners()
        if now.hour == 0 and now.minute == 0:
            entry.async_create_background_task(
                hass,
                coordinator.async_request_refresh(),
                f"ecofix_midnight_refresh_{entry.entry_id}",
            )

    entry.async_on_unload(
        async_track_time_change(
            hass,
            _handle_quarter_boundary,
            minute=[0, 15, 30, 45],
            second=0,
        )
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EcofixConfigEntry) -> bool:
    """Unload an Ecofix config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
