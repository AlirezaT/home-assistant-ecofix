"""Daily notifications for Ecofix contract-formula fallback usage."""

from __future__ import annotations

import asyncio

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_FALLBACK_NOTIFICATIONS,
    DEFAULT_FALLBACK_NOTIFICATIONS,
    DOMAIN,
)
from .coordinator import EcofixCoordinator
from .models import (
    contract_formula_fallback_points,
    effective_personal_points,
)

_STORAGE_VERSION = 1
_LAST_NOTIFIED_DATE = "last_notified_date"


class EcofixFallbackNotifier:
    """Create at most one fallback notification per local calendar day."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[EcofixCoordinator],
        coordinator: EcofixCoordinator,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self._notification_id = f"{DOMAIN}_fallback_{entry.entry_id}"
        self._store = Store[dict[str, str]](
            hass,
            _STORAGE_VERSION,
            f"{DOMAIN}.fallback_notifications.{entry.entry_id}",
            private=True,
        )
        self._lock = asyncio.Lock()
        self._loaded = False
        self._last_notified_date: str | None = None

    @callback
    def schedule_check(self) -> None:
        """Schedule a fallback notification check after coordinator updates."""
        self.entry.async_create_background_task(
            self.hass,
            self.async_check(),
            f"ecofix_fallback_notification_{self.entry.entry_id}",
        )

    async def async_check(self) -> None:
        """Notify once today when one or more personal-price slots use fallback."""
        async with self._lock:
            if not self._loaded:
                stored = await self._store.async_load()
                if stored is not None:
                    self._last_notified_date = stored.get(_LAST_NOTIFIED_DATE)
                self._loaded = True

            enabled = self.entry.options.get(
                CONF_FALLBACK_NOTIFICATIONS,
                DEFAULT_FALLBACK_NOTIFICATIONS,
            )
            data = self.coordinator.data
            fallback_points = (
                contract_formula_fallback_points(data) if data is not None else ()
            )
            if not enabled or not fallback_points:
                persistent_notification.async_dismiss(
                    self.hass,
                    self._notification_id,
                )
                return

            today = (
                dt_util.now().astimezone(self.coordinator.timezone).date().isoformat()
            )
            if self._last_notified_date == today:
                return

            effective_count = len(effective_personal_points(data))
            fallback_count = len(fallback_points)
            interval_word = "interval" if fallback_count == 1 else "intervals"
            persistent_notification.async_create(
                self.hass,
                (
                    f"Ecofix did not provide {fallback_count} of {effective_count} "
                    f"personal price {interval_word}. Only those intervals are "
                    "using the verified contract-formula estimate; available "
                    "Ecofix prices still take precedence and the existing price "
                    "entities remain unchanged. Turn off 'Fallback notifications' "
                    "on the Ecofix device to disable this daily notification."
                ),
                title="Ecofix price fallback active",
                notification_id=self._notification_id,
            )
            self._last_notified_date = today
            await self._store.async_save({_LAST_NOTIFIED_DATE: today})
