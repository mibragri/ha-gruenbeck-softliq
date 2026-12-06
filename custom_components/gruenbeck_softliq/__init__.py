"""Grünbeck softliQ (unofficial) integration."""

import aiohttp

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .client import GruenbeckClient, TokenSet
from .const import CONF_TOKENS, DOMAIN, live_fault_issue_id
from .coordinator import GruenbeckCoordinator

type GruenbeckConfigEntry = ConfigEntry[GruenbeckCoordinator]

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]


def create_session(hass: HomeAssistant, *, auto_cleanup: bool) -> aiohttp.ClientSession:
    """A session of our own: the sign-in needs its own cookie jar.

    HA's connector is shared, so the session is never closed, only detached: with
    auto_cleanup HA detaches it on unload; without, the caller must call detach().
    """
    return async_create_clientsession(
        hass,
        auto_cleanup=auto_cleanup,
        cookie_jar=aiohttp.CookieJar(quote_cookie=False),
    )


def _create_client(hass: HomeAssistant, entry: GruenbeckConfigEntry) -> GruenbeckClient:
    session = create_session(hass, auto_cleanup=True)
    username, password = entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD]

    def save_tokens(tokens: TokenSet) -> None:
        # Once this client is being unloaded, or reauth/reconfigure stored other credentials, its tokens
        # are stale: writing them would overwrite the tokens the flow stored for the new sign-in.
        if entry.state not in (
            ConfigEntryState.SETUP_IN_PROGRESS,
            ConfigEntryState.LOADED,
        ):
            return
        if (
            entry.data.get(CONF_USERNAME) != username
            or entry.data.get(CONF_PASSWORD) != password
        ):
            return
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_TOKENS: tokens.as_dict()}
        )

    return GruenbeckClient(
        session,
        username,
        password,
        tokens=TokenSet.from_dict(entry.data.get(CONF_TOKENS)),
        on_tokens=save_tokens,
    )


async def async_setup_entry(hass: HomeAssistant, entry: GruenbeckConfigEntry) -> bool:
    """Set up one softener: client, first refresh, platforms, live loop."""
    # The coordinator registers its own shutdown on unload; the live session is stopped in async_unload_entry.
    coordinator = GruenbeckCoordinator(hass, entry, _create_client(hass, entry))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.start_live()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GruenbeckConfigEntry) -> bool:
    """Unload the platforms, then stop live while the HTTP session is still attached."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        # Before the unload callbacks detach the HTTP session: a running live session must still leave.
        await entry.runtime_data.async_stop_live()
        _delete_issues(hass, entry)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: GruenbeckConfigEntry) -> None:
    """Remove the entry's repair issue."""
    _delete_issues(hass, entry)


def _delete_issues(hass: HomeAssistant, entry: GruenbeckConfigEntry) -> None:
    ir.async_delete_issue(hass, DOMAIN, live_fault_issue_id(entry.entry_id))
