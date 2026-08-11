"""Switch platform for Ecofix fallback notifications."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import EcofixConfigEntry
from .const import (
    CONF_FALLBACK_NOTIFICATIONS,
    CONF_GSRN,
    CONF_PRODUCT_NAME,
    DEFAULT_FALLBACK_NOTIFICATIONS,
    DOMAIN,
    PORTAL_URL,
)
from .coordinator import EcofixCoordinator

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcofixConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Ecofix fallback notification switch."""
    async_add_entities([EcofixFallbackNotificationSwitch(entry.runtime_data, entry)])


class EcofixFallbackNotificationSwitch(
    CoordinatorEntity[EcofixCoordinator], SwitchEntity
):
    """Allow daily fallback notifications to be disabled per config entry."""

    _attr_has_entity_name = True
    _attr_translation_key = "fallback_notifications"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:message-alert-outline"

    def __init__(
        self,
        coordinator: EcofixCoordinator,
        entry: EcofixConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self.entry = entry
        gsrn = str(entry.data[CONF_GSRN])
        self._attr_unique_id = f"{gsrn}_fallback_notifications"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, gsrn)},
            name="Ecofix",
            manufacturer="Ecofix Gas & Power",
            model=str(entry.data.get(CONF_PRODUCT_NAME, "Ecofix")),
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=PORTAL_URL,
        )

    @property
    def is_on(self) -> bool:
        """Return whether daily fallback notifications are enabled."""
        return self.entry.options.get(
            CONF_FALLBACK_NOTIFICATIONS,
            DEFAULT_FALLBACK_NOTIFICATIONS,
        )

    async def async_turn_on(self, **kwargs: object) -> None:
        """Enable daily fallback notifications."""
        self._async_set_enabled(True)

    async def async_turn_off(self, **kwargs: object) -> None:
        """Disable daily fallback notifications."""
        self._async_set_enabled(False)

    def _async_set_enabled(self, enabled: bool) -> None:
        """Persist the preference and update the switch and notifier."""
        self.hass.config_entries.async_update_entry(
            self.entry,
            options={
                **self.entry.options,
                CONF_FALLBACK_NOTIFICATIONS: enabled,
            },
        )
        self.coordinator.async_update_listeners()
