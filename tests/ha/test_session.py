"""The entry's client session is owned by HA: auto cleanup on, own cookie jar."""

from unittest.mock import MagicMock, patch

import aiohttp
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gruenbeck_softliq import _create_client
from custom_components.gruenbeck_softliq.client import TokenSet
from custom_components.gruenbeck_softliq.const import (
    CONF_DEVICE_ID,
    CONF_TOKENS,
    DOMAIN,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME

TARGET = "custom_components.gruenbeck_softliq.async_create_clientsession"


async def test_entry_session_uses_auto_cleanup_and_own_cookie_jar(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_DEVICE_ID: "d"},
    )
    entry.add_to_hass(hass)
    with patch(TARGET, return_value=MagicMock()) as create:
        _create_client(hass, entry)
    kwargs = create.call_args.kwargs
    assert kwargs.get("auto_cleanup", True) is True
    assert isinstance(kwargs["cookie_jar"], aiohttp.CookieJar)


def _token_callback(hass, entry):
    with (
        patch(TARGET, return_value=MagicMock()),
        patch("custom_components.gruenbeck_softliq.GruenbeckClient") as factory,
    ):
        _create_client(hass, entry)
    return factory.call_args.kwargs["on_tokens"]


TOKENS = TokenSet("acc-new", "ref-new", 4102444800.0, "/tenant.example/B2C_1A_SignInUp")


async def test_tokens_are_saved_while_loaded(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_DEVICE_ID: "d"},
    )
    entry.add_to_hass(hass)
    save = _token_callback(hass, entry)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    save(TOKENS)
    assert entry.data[CONF_TOKENS] == TOKENS.as_dict()


async def test_tokens_after_unload_are_ignored(hass):
    """A late token refresh of the old client must not overwrite what reauth/reconfigure stored."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_DEVICE_ID: "d"},
    )
    entry.add_to_hass(hass)
    save = _token_callback(hass, entry)
    entry.mock_state(hass, ConfigEntryState.UNLOAD_IN_PROGRESS)
    save(TOKENS)
    assert CONF_TOKENS not in entry.data


async def test_tokens_of_the_old_account_are_ignored(hass):
    """Reconfigure stores new credentials before the old client is unloaded."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_DEVICE_ID: "d"},
    )
    entry.add_to_hass(hass)
    save = _token_callback(hass, entry)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_USERNAME: "other"}
    )
    save(TOKENS)
    assert CONF_TOKENS not in entry.data


async def test_failed_platform_unload_keeps_live_running(hass, setup_integration):
    from custom_components.gruenbeck_softliq import async_unload_entry

    coordinator = setup_integration.runtime_data
    with patch.object(
        hass.config_entries, "async_unload_platforms", return_value=False
    ):
        assert not await async_unload_entry(hass, setup_integration)
    assert not coordinator._shutdown
    assert (
        coordinator._live_unsub is not None
    )  # the first live session is still scheduled
