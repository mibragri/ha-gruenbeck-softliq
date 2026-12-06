"""Polling, live sessions and writes for one softener."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import logging
import time
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import AuthError, DailyUsage, GruenbeckClient, GruenbeckError, LoginPageChangedError, SoftenerDevice
from .const import CONF_DEVICE_ID, DOMAIN, EVENT_ERROR
from .schedule import REST_INTERVAL_S, backoff_interval, history_due

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class SoftenerData:
    device: SoftenerDevice
    parameters: dict[str, Any]
    realtime: dict[str, Any] = field(default_factory=dict)
    salt_history: tuple[DailyUsage, ...] = ()
    water_history: tuple[DailyUsage, ...] = ()
    live_ok: bool = False
    last_live: datetime | None = None
    live_fault_since: datetime | None = None


class GruenbeckCoordinator(DataUpdateCoordinator[SoftenerData]):
    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: GruenbeckClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=timedelta(seconds=REST_INTERVAL_S))
        self.client = client
        self.device_id: str = entry.data[CONF_DEVICE_ID]
        self._failures = 0
        self._history_fetched: float | None = None
        self._seen_errors: set[tuple[Any, ...]] = set()
        self._errors_primed = False
        self._live_unsub: Callable[[], None] | None = None

    async def _async_update_data(self) -> SoftenerData:
        try:
            device = await self.client.device(self.device_id)
            parameters = await self.client.parameters(self.device_id)
            salt = water = None
            if history_due(self._history_fetched, time.monotonic()):
                salt = tuple(await self.client.salt_history(self.device_id))
                water = tuple(await self.client.water_history(self.device_id))
                self._history_fetched = time.monotonic()
        except AuthError as err:
            raise ConfigEntryAuthFailed("Grünbeck sign-in required") from err
        except LoginPageChangedError as err:
            self._set_backoff(failed=True)
            raise UpdateFailed(f"Grünbeck login page structure changed, the integration needs an update ({err})") from err
        except GruenbeckError as err:
            self._set_backoff(failed=True)
            raise UpdateFailed(f"Grünbeck cloud error: {err}") from err
        self._set_backoff(failed=False)
        self._fire_new_errors(device)
        # Read self.data only now: a live session may have updated it while we awaited.
        current = self.data
        if current is None:
            return SoftenerData(device=device, parameters=parameters, salt_history=salt or (), water_history=water or ())
        return replace(
            current,
            device=device,
            parameters=parameters,
            salt_history=salt if salt is not None else current.salt_history,
            water_history=water if water is not None else current.water_history,
        )

    def _set_backoff(self, *, failed: bool) -> None:
        self._failures = self._failures + 1 if failed else 0
        self.update_interval = timedelta(seconds=backoff_interval(self._failures))

    def _fire_new_errors(self, device: SoftenerDevice) -> None:
        for error in device.unresolved_errors:
            key = (error.code, error.date, error.message)
            if key in self._seen_errors:
                continue
            self._seen_errors.add(key)
            if self._errors_primed:
                self.hass.bus.async_fire(EVENT_ERROR, {
                    "entry_id": self.config_entry.entry_id,
                    "code": error.code,
                    "message": error.message,
                    "description": error.description,
                    "type": error.type,
                    "date": error.date.isoformat() if error.date else None,
                })
        self._errors_primed = True

    @callback
    def _cancel_live(self) -> None:
        if self._live_unsub is not None:
            self._live_unsub()
            self._live_unsub = None

    async def async_shutdown(self) -> None:
        self._cancel_live()
        await super().async_shutdown()
