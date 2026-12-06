"""The entry's client session is owned by HA: auto cleanup on, own cookie jar."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import aiohttp

from custom_components.gruenbeck_softliq import _create_client
from custom_components.gruenbeck_softliq.const import CONF_DEVICE_ID, DOMAIN
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from pytest_homeassistant_custom_component.common import MockConfigEntry

TARGET = "custom_components.gruenbeck_softliq.async_create_clientsession"


async def test_entry_session_uses_auto_cleanup_and_own_cookie_jar(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_DEVICE_ID: "d"})
    entry.add_to_hass(hass)
    with patch(TARGET, return_value=MagicMock()) as create:
        _create_client(hass, entry)
    kwargs = create.call_args.kwargs
    assert kwargs.get("auto_cleanup", True) is True
    assert isinstance(kwargs["cookie_jar"], aiohttp.CookieJar)
