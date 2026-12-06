"""The diagnostics download contains no personal data or secrets."""

import json
from unittest.mock import patch

from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.gruenbeck_softliq.const import CONF_TOKENS


async def test_diagnostics_redacted(hass, hass_client, entry, client):
    client.extra_recent = [
        {
            "method": "GET",
            "path": "/api/realtime/negotiate",
            "status": 200,
            "body": {
                "url": "https://x.example/client/?hub=gruenbeck",
                "accessToken": "ws-secret-token",
            },
        },
        {
            "method": "GET",
            "path": "/api/other",
            "status": 200,
            # unlisted keys: only the known secret values can catch these
            "body": {
                "sasToken": "acc-secret",
                "note": "refresh ref-secret",
                "echo": "correct-password",
                "who": "owner@example.invalid",
            },
        },
    ]
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_TOKENS: {"access_token": "acc-secret", "refresh_token": "ref-secret"},
        },
    )
    with patch(
        "custom_components.gruenbeck_softliq._create_client", return_value=client
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    result = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    text = json.dumps(result)
    for secret in (
        "SN0000TEST",
        "dev-0001",
        "owner@example.invalid",
        "correct-password",
        "installer@example.invalid",
        "Installer Example",
        "ws-secret-token",
        "acc-secret",
        "ref-secret",
    ):
        assert secret not in text, secret
    assert result["parameters"]["pmode"] == 2
    assert result["live"]["ok"] is False
    assert result["recent_responses"]
    assert any(
        r["path"] == "/api/realtime/negotiate" for r in result["recent_responses"]
    )


async def test_short_secrets_do_not_mangle_values(hass, hass_client, entry, client):
    """A secret shorter than 6 characters would replace parts of ordinary values; keys still redact it."""
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, "password": "00"})
    with patch(
        "custom_components.gruenbeck_softliq._create_client", return_value=client
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    result = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert result["parameters"]["pregmo1"] == "02:00"
    assert result["entry"]["password"] == "**REDACTED**"
