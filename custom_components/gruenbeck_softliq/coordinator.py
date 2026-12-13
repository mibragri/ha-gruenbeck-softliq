"""Polling, live sessions and writes for one softener."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import logging
import time
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client import (
    AuthError,
    DailyUsage,
    GruenbeckClient,
    GruenbeckError,
    LiveStartError,
    LoginPageChangedError,
    SoftenerDevice,
    TokenRejectedError,
    WriteError,
    mask,
)
from .const import (
    CONF_DEVICE_ID,
    DOMAIN,
    EVENT_ERROR,
    ISSUE_LIVE_FAULT,
    live_fault_issue_id,
)
from .schedule import (
    LIVE_ACTIVE_DELAY_S,
    LIVE_DURATION_S,
    LIVE_FIRST_DELAY_S,
    REST_INTERVAL_S,
    backoff_interval,
    history_due,
    needs_repair,
    next_live_delay,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)
LIVE_STOP_TIMEOUT_S = 10.0  # as long as HA itself waits for an entry's tasks on unload


@dataclass(frozen=True)
class SoftenerData:
    """Everything the entities show."""

    device: SoftenerDevice
    parameters: dict[str, Any]
    realtime: dict[str, Any] = field(default_factory=dict)
    salt_history: tuple[DailyUsage, ...] = ()
    water_history: tuple[DailyUsage, ...] = ()
    live_ok: bool = False
    last_live: datetime | None = None
    live_fault_since: datetime | None = None


class GruenbeckCoordinator(DataUpdateCoordinator[SoftenerData]):
    """REST polling, live sessions and writes for one softener."""

    config_entry: ConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: GruenbeckClient
    ) -> None:
        """Poll every 6 minutes; live sessions run on their own timer. Entities update only on changes."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=REST_INTERVAL_S),
            always_update=False,
        )
        self.client = client
        self.device_id: str = entry.data[CONF_DEVICE_ID]
        self._failures = 0
        self._history_fetched: float | None = None
        self._history_failing = False
        self._seen_errors: set[tuple[Any, ...]] = set()
        self._errors_primed = False
        self._live_unsub: Callable[[], None] | None = None
        self._live_task: asyncio.Task[None] | None = None
        self._live_again = False
        self._shutdown = False
        self._unexpected_logged = False
        # Confirmed writes; a poll during which one was confirmed keeps the confirmed values.
        self._writes = 0
        # Start of the known firmware hang: live start answered 5xx while REST works. Drives the repair issue only.
        self._repair_since: datetime | None = None

    async def _async_update_data(self) -> SoftenerData:
        writes = self._writes
        try:
            device = await self.client.device(self.device_id)
            parameters = await self.client.parameters(self.device_id)
            salt, water = await self._fetch_history()
        except TokenRejectedError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="access_denied"
            ) from err
        except AuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except LoginPageChangedError as err:
            # Also a lockout or captcha page: retrying would re-send the password, so ask the user (R13).
            _LOGGER.info(
                "Grünbeck sign-in did not go as expected: %s", self._mask(str(err))
            )
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="login_blocked"
            ) from err
        except GruenbeckError as err:
            self._repair_since = None
            self._set_backoff(failed=True)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cloud_error",
                translation_placeholders={"error": self._mask(str(err))},
            ) from err
        self._set_backoff(failed=False)
        self._fire_new_errors(device)
        # Read self.data only now: a live session may have updated it while we awaited.
        current = self.data
        if current is None:
            return SoftenerData(
                device=device,
                parameters=parameters,
                salt_history=salt or (),
                water_history=water or (),
            )
        self._update_versions(current.device, device)
        if self._writes != writes:
            # A write was confirmed while this poll ran: keep what it confirmed.
            parameters = current.parameters
        return replace(
            current,
            device=device,
            parameters=parameters,
            salt_history=salt if salt is not None else current.salt_history,
            water_history=water if water is not None else current.water_history,
        )

    def _update_versions(self, old: SoftenerDevice, new: SoftenerDevice) -> None:
        """Entities set the versions only when added; later firmware updates go to the registry here."""
        versions = (new.software_version, new.hardware_version)
        if versions == (old.software_version, old.hardware_version):
            return
        registry = dr.async_get(self.hass)
        # The entry's only device is this softener. Not async_get_device: deprecated (an error in HA 2026.10 tests).
        for entry in dr.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            registry.async_update_device(
                entry.id, sw_version=versions[0], hw_version=versions[1]
            )

    async def _fetch_history(
        self,
    ) -> tuple[tuple[DailyUsage, ...] | None, tuple[DailyUsage, ...] | None]:
        """Hourly history; a failure keeps the previous values and is retried an hour later."""
        if not history_due(self._history_fetched, time.monotonic()):
            return None, None
        try:
            salt = tuple(await self.client.salt_history(self.device_id))
            water = tuple(await self.client.water_history(self.device_id))
        except AuthError, LoginPageChangedError:
            raise
        except GruenbeckError as err:
            self._history_fetched = time.monotonic()
            if not self._history_failing:
                _LOGGER.info(
                    "Grünbeck history not available, keeping the previous values: %s",
                    self._mask(str(err)),
                )
            self._history_failing = True
            return None, None
        self._history_fetched = time.monotonic()
        if self._history_failing:
            _LOGGER.info("Grünbeck history available again")
        self._history_failing = False
        return salt, water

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
                self.hass.bus.async_fire(
                    EVENT_ERROR,
                    {
                        "entry_id": self.config_entry.entry_id,
                        "code": error.code,
                        "message": error.message,
                        "description": error.description,
                        "type": error.type,
                        "date": error.date.isoformat() if error.date else None,
                    },
                )
        self._errors_primed = True

    def _mask(self, text: str) -> str:
        """Hide the device id and serial in texts that reach the log."""
        serial = self.data.device.serial if self.data else ""
        return mask(text, (self.device_id, serial), "<device>")

    @property
    def _issue_id(self) -> str:
        return live_fault_issue_id(self.config_entry.entry_id)

    @callback
    def start_live(self) -> None:
        """Start the live loop after setup."""
        self._schedule_live(LIVE_FIRST_DELAY_S)

    @callback
    def request_live_soon(self) -> None:
        """Run a live session right away, e.g. after starting a regeneration."""
        self._schedule_live(LIVE_ACTIVE_DELAY_S)

    @callback
    def _schedule_live(self, delay: float) -> None:
        if self._shutdown:
            return
        self._cancel_live()
        self._live_unsub = async_call_later(self.hass, delay, self._live_due)

    @callback
    def _live_due(self, _now: datetime) -> None:
        # Shutdown cancels this timer, so it never fires after shutdown.
        self._live_unsub = None
        if self._live_task is not None and not self._live_task.done():
            self._live_again = True  # a session is running; follow up when it ends
            return
        self._live_task = self.config_entry.async_create_background_task(
            self.hass, self._run_live(), f"{DOMAIN} live session"
        )

    async def _run_live(self) -> None:
        # Live starts only after the first refresh succeeded, so self.data is set.
        # Unloading cancels this task, and the detached session may raise instead of the
        # cancellation: every except clause therefore returns first while shutting down.
        values: dict[str, Any] = {}
        try:
            values = await self.client.live(
                self.device_id, self.data.device.serial, LIVE_DURATION_S
            )
        except TokenRejectedError as err:
            if self._shutdown:
                return
            self._live_failed(str(err))
        except AuthError, LoginPageChangedError:
            if not self._shutdown:
                self._stop_live_for_sign_in()
            return
        except GruenbeckError as err:
            if self._shutdown:
                return
            self._live_failed(
                str(err),
                firmware_hang=isinstance(err, LiveStartError)
                and self.last_update_success,
            )
        except Exception as err:
            if self._shutdown:
                return
            # Traceback once until live works again, then only a short line.
            if not self._unexpected_logged:
                self._unexpected_logged = True
                _LOGGER.exception("Unexpected error in live session")
            else:
                _LOGGER.debug(
                    "Unexpected error in live session: %s", type(err).__name__
                )
            self._live_failed(f"unexpected {type(err).__name__}")
        else:
            # Shutdown cancels this task, so a result never arrives after it.
            self._live_succeeded(values)
        if self._live_again:
            self._live_again = False
            self._schedule_live(LIVE_ACTIVE_DELAY_S)
        elif self._live_unsub is None:
            # Only this session's values: merged older ones (e.g. a stale flow) must not keep 1 s repeats going.
            self._schedule_live(next_live_delay(self.data.live_ok, values))
        # else: a session was requested while this one ran and its timer is pending; keep it.

    @callback
    def _stop_live_for_sign_in(self) -> None:
        """No automatic password retries (R13): mark live down, ask for a new sign-in, stop the loop."""
        self._publish(replace(self.data, live_ok=False))
        self.config_entry.async_start_reauth(self.hass)
        # Also cancels a session requested meanwhile.
        self._cancel_live()
        self._live_again = False

    @callback
    def _publish(self, data: SoftenerData) -> None:
        """Update entities without rescheduling REST polling (async_set_updated_data would)."""
        if data == self.data:
            return
        self.data = data
        self.async_update_listeners()

    @callback
    def _live_succeeded(self, values: dict[str, Any]) -> None:
        if self.data.live_fault_since is not None:
            _LOGGER.info("Live connection works again")
        self._publish(
            replace(
                self.data,
                realtime={**self.data.realtime, **values},
                live_ok=True,
                last_live=dt_util.utcnow(),
                live_fault_since=None,
            )
        )
        self._repair_since = None
        self._unexpected_logged = False
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)

    @callback
    def _live_failed(self, reason: str, *, firmware_hang: bool = False) -> None:
        """Mark live down. Only the known firmware hang starts or extends the repair clock."""
        now = dt_util.utcnow()
        since = self.data.live_fault_since or now
        if self.data.live_fault_since is None:
            _LOGGER.info("Live session failed: %s", self._mask(reason))
        self._publish(replace(self.data, live_ok=False, live_fault_since=since))
        self._repair_since = (self._repair_since or now) if firmware_hang else None
        if needs_repair(self._repair_since, now):
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_LIVE_FAULT,
                translation_placeholders={"name": self.data.device.name},
            )

    async def async_write(self, changes: dict[str, Any]) -> None:
        """Write parameters; the state changes only after the device confirms them."""
        try:
            confirmed = await self.client.set_parameters(self.device_id, changes)
        except (AuthError, LoginPageChangedError) as err:
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="sign_in_required"
            ) from err
        except WriteError as err:
            # The client cannot tell a refused value from an unconfirmed one, so no ServiceValidationError.
            # The device may have changed anyway: show what it really has.
            await self.async_request_refresh()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_not_confirmed",
                translation_placeholders={"error": self._mask(str(err))},
            ) from err
        except GruenbeckError as err:
            await self.async_request_refresh()
            raise self._cloud_error(err) from err
        self._writes += 1
        self._publish(
            replace(self.data, parameters={**self.data.parameters, **confirmed})
        )
        await self.async_request_refresh()

    async def async_regenerate(self) -> None:
        """Start a regeneration and follow it with a live session."""
        try:
            await self.client.regenerate(self.device_id)
        except (AuthError, LoginPageChangedError) as err:
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="sign_in_required"
            ) from err
        except GruenbeckError as err:
            raise self._cloud_error(err) from err
        self.request_live_soon()

    def _cloud_error(self, err: GruenbeckError) -> HomeAssistantError:
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="cloud_error",
            translation_placeholders={"error": self._mask(str(err))},
        )

    @callback
    def _cancel_live(self) -> None:
        if self._live_unsub is not None:
            self._live_unsub()
            self._live_unsub = None

    async def async_stop_live(self) -> None:
        """Stop the live loop; a running session is cancelled and waited for, so it can still leave the device.

        Called from async_unload_entry: HA detaches the HTTP session in an unload callback, which runs
        before background tasks are cancelled, and realtime/leave needs the session.
        """
        self._shutdown = True
        self._cancel_live()
        task, self._live_task = self._live_task, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=LIVE_STOP_TIMEOUT_S)

    async def async_shutdown(self) -> None:
        """Stop live and polling."""
        await self.async_stop_live()
        await super().async_shutdown()
