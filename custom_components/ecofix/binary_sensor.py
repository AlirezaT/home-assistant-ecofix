"""Binary sensor platform for Ecofix fallback status."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import EcofixConfigEntry
from .const import (
    ATTR_SOURCE,
    CONF_GSRN,
    CONF_PRODUCT_NAME,
    DOMAIN,
    PORTAL_URL,
    SOURCE_CONTRACT_FORMULA,
    SOURCE_PERSONAL,
)
from .coordinator import EcofixCoordinator
from .models import (
    contract_formula_fallback_points,
    effective_personal_points,
)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcofixConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Ecofix fallback status sensor."""
    async_add_entities([EcofixFallbackBinarySensor(entry.runtime_data, entry)])


class EcofixFallbackBinarySensor(
    CoordinatorEntity[EcofixCoordinator], BinarySensorEntity
):
    """Report whether any personal-price intervals currently use fallback."""

    _attr_has_entity_name = True
    _attr_translation_key = "fallback_active"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:alert-circle-outline"

    def __init__(
        self,
        coordinator: EcofixCoordinator,
        entry: EcofixConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        gsrn = str(entry.data[CONF_GSRN])
        self._attr_unique_id = f"{gsrn}_fallback_active"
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
        """Return whether at least one current forecast point uses fallback."""
        return bool(
            self.coordinator.data
            and contract_formula_fallback_points(self.coordinator.data)
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Describe how much of the personal-price forecast uses fallback."""
        data = self.coordinator.data
        if data is None:
            return {}
        effective_points = effective_personal_points(data)
        fallback_points = contract_formula_fallback_points(data)
        fallback_count = len(fallback_points)
        attributes: dict[str, Any] = {
            ATTR_SOURCE: (
                SOURCE_CONTRACT_FORMULA if fallback_count else SOURCE_PERSONAL
            ),
            "fallback_price_count": fallback_count,
            "api_price_count": len(effective_points) - fallback_count,
            "effective_price_count": len(effective_points),
            "partial_fallback": 0 < fallback_count < len(effective_points),
            "fallback_dates": sorted(
                {
                    point.start.astimezone(self.coordinator.timezone).date().isoformat()
                    for point in fallback_points
                }
            ),
        }
        if fallback_count and data.contract_formula is not None:
            attributes["formula"] = data.contract_formula.description
            attributes["warning"] = (
                "Only missing Ecofix personal-price intervals are estimated."
            )
        return attributes
