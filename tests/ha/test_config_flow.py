"""Setup, credential takeover from gruenbeck_cloud, reauth and reconfigure."""

from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gruenbeck_softliq.client import (
    AuthError,
    CloudConnectionError,
    LoginPageChangedError,
    TokenSet,
)
from custom_components.gruenbeck_softliq.const import (
    CONF_DEVICE_ID,
    CONF_TOKENS,
    DOMAIN,
    OLD_DOMAIN,
)
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.data_entry_flow import FlowResultType

VALIDATE = "custom_components.gruenbeck_softliq.config_flow.validate_account"
SETUP = "custom_components.gruenbeck_softliq.async_setup_entry"
CREDS = {CONF_USERNAME: "owner@example.invalid", CONF_PASSWORD: "correct-password"}


@pytest.fixture(autouse=True)
def no_setup():
    with patch(SETUP, return_value=True):
        yield


async def start(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def test_credentials_flow(hass, client):
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "credentials"
    with patch(VALIDATE, AsyncMock(return_value=[client.device_data])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], CREDS
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {**CREDS, CONF_DEVICE_ID: "dev-0001", CONF_TOKENS: None}
    assert result["result"].unique_id == "dev-0001"


async def test_takeover_copies_old_credentials(hass, client):
    old = MockConfigEntry(
        domain=OLD_DOMAIN,
        data={
            CONF_USERNAME: "old@example.invalid",
            CONF_PASSWORD: "old-secret",
            "device_id": "x",
        },
    )
    old.add_to_hass(hass)
    before = dict(old.data)
    validate = AsyncMock(return_value=[client.device_data])
    with patch(VALIDATE, validate):
        result = await start(hass)
        assert result["type"] is FlowResultType.MENU
        validate.assert_not_awaited()
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "takeover"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_USERNAME] == "old@example.invalid"
    assert result["data"][CONF_PASSWORD] == "old-secret"
    assert validate.await_args.args[1:] == ("old@example.invalid", "old-secret")
    assert dict(old.data) == before


async def test_takeover_with_rejected_credentials_asks(hass):
    MockConfigEntry(
        domain=OLD_DOMAIN,
        data={CONF_USERNAME: "old@example.invalid", CONF_PASSWORD: "old-secret"},
    ).add_to_hass(hass)
    result = await start(hass)
    with patch(VALIDATE, AsyncMock(side_effect=AuthError("x"))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "takeover"}
        )
    assert result["step_id"] == "credentials" and result["errors"] == {
        "base": "invalid_auth"
    }
    schema_defaults = {str(k): k.description for k in result["data_schema"].schema}
    assert schema_defaults[CONF_USERNAME] == {"suggested_value": "old@example.invalid"}
    assert not schema_defaults[CONF_PASSWORD]


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (AuthError("x"), "invalid_auth"),
        (CloudConnectionError("x"), "cannot_connect"),
        (LoginPageChangedError("x"), "login_page_changed"),
        (RuntimeError("x"), "unknown"),
    ],
)
async def test_errors(hass, error, key):
    result = await start(hass)
    with patch(VALIDATE, AsyncMock(side_effect=error)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], CREDS
        )
    assert result["errors"] == {"base": key}


async def test_no_devices(hass):
    result = await start(hass)
    with patch(VALIDATE, AsyncMock(return_value=[])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], CREDS
        )
    assert result["errors"] == {"base": "no_devices"}


async def test_choose_between_devices(hass, client):
    second = replace(client.device_data, id="dev-0002", name="Second")
    result = await start(hass)
    with patch(VALIDATE, AsyncMock(return_value=[client.device_data, second])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], CREDS
        )
        assert result["step_id"] == "device"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: "dev-0002"}
        )
    assert (
        result["type"] is FlowResultType.CREATE_ENTRY
        and result["data"][CONF_DEVICE_ID] == "dev-0002"
    )


async def test_already_configured(hass, entry, client):
    entry.add_to_hass(hass)
    result = await start(hass)
    with patch(VALIDATE, AsyncMock(return_value=[client.device_data])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], CREDS
        )
    assert (
        result["type"] is FlowResultType.ABORT
        and result["reason"] == "already_configured"
    )


async def test_reauth(hass, entry, client):
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TOKENS: {"access_token": "a"}}
    )
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    with patch(VALIDATE, AsyncMock(return_value=[client.device_data])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new-password"}
        )
    assert (
        result["type"] is FlowResultType.ABORT
        and result["reason"] == "reauth_successful"
    )
    assert entry.data[CONF_PASSWORD] == "new-password"
    assert entry.data[CONF_TOKENS] is None


async def test_reauth_wrong_account(hass, entry, client):
    entry.add_to_hass(hass)
    before = dict(entry.data)
    result = await entry.start_reauth_flow(hass)
    other = replace(client.device_data, id="dev-9999")
    with patch(VALIDATE, AsyncMock(return_value=[other])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "x"}
        )
    assert result["reason"] == "wrong_account"
    assert dict(entry.data) == before


async def test_reconfigure(hass, entry, client):
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    with patch(VALIDATE, AsyncMock(return_value=[client.device_data])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: "new@example.invalid", CONF_PASSWORD: "p"},
        )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_USERNAME] == "new@example.invalid"
    assert entry.data[CONF_TOKENS] is None


async def test_reconfigure_wrong_account(hass, entry, client):
    entry.add_to_hass(hass)
    before = dict(entry.data)
    result = await entry.start_reconfigure_flow(hass)
    other = replace(client.device_data, id="dev-9999")
    with patch(VALIDATE, AsyncMock(return_value=[other])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], CREDS
        )
    assert result["reason"] == "wrong_account"
    assert dict(entry.data) == before


async def test_validate_account_detaches_session(hass, client):
    from custom_components.gruenbeck_softliq.config_flow import validate_account

    session = MagicMock(close=AsyncMock(), detach=MagicMock())
    fake = MagicMock()
    fake.devices = AsyncMock(return_value=[client.device_data])
    with (
        patch(
            "custom_components.gruenbeck_softliq.config_flow.create_session",
            return_value=session,
        ),
        patch(
            "custom_components.gruenbeck_softliq.config_flow.GruenbeckClient",
            return_value=fake,
        ),
    ):
        assert await validate_account(hass, "u", "p") == [client.device_data]
    session.detach.assert_called_once_with()
    session.close.assert_not_awaited()


async def test_validate_account_detaches_session_on_error(hass):
    from custom_components.gruenbeck_softliq.config_flow import validate_account

    session = MagicMock(close=AsyncMock(), detach=MagicMock())
    fake = MagicMock()
    fake.devices = AsyncMock(side_effect=AuthError("x"))
    with (
        patch(
            "custom_components.gruenbeck_softliq.config_flow.create_session",
            return_value=session,
        ),
        patch(
            "custom_components.gruenbeck_softliq.config_flow.GruenbeckClient",
            return_value=fake,
        ),
    ):
        with pytest.raises(AuthError):
            await validate_account(hass, "u", "p")
    session.detach.assert_called_once_with()
    session.close.assert_not_awaited()


async def test_reauth_shows_login_page_changed(hass, entry):
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    with patch(VALIDATE, AsyncMock(side_effect=LoginPageChangedError("x"))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "p"}
        )
    assert result["step_id"] == "reauth_confirm" and result["errors"] == {
        "base": "login_page_changed"
    }


TOKENS = TokenSet(
    "acc-flow", "ref-flow", 4102444800.0, "/tenant.example/B2C_1A_SignInUp"
)


def signing_in(devices):
    """validate_account stand-in that reports tokens like a real sign-in."""

    async def validate(hass, username, password, *, on_tokens=None):
        if on_tokens is not None:
            on_tokens(TOKENS)
        return devices

    return validate


async def test_sign_in_tokens_are_kept_for_setup(hass, client):
    """Setup reuses the flow's tokens instead of sending the password a second time."""
    result = await start(hass)
    with patch(VALIDATE, signing_in([client.device_data])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], CREDS
        )
    assert result["data"][CONF_TOKENS] == TOKENS.as_dict()


async def test_reauth_keeps_new_tokens(hass, entry, client):
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    with patch(VALIDATE, signing_in([client.device_data])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new-password"}
        )
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_TOKENS] == TOKENS.as_dict()


async def test_reconfigure_keeps_new_tokens(hass, entry, client):
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    with patch(VALIDATE, signing_in([client.device_data])):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: "new@example.invalid", CONF_PASSWORD: "p"},
        )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_TOKENS] == TOKENS.as_dict()


async def test_validate_account_reports_tokens(hass, client):
    from custom_components.gruenbeck_softliq.config_flow import validate_account

    session = MagicMock(detach=MagicMock())
    fake = MagicMock()
    fake.devices = AsyncMock(return_value=[client.device_data])
    saved = []
    with (
        patch(
            "custom_components.gruenbeck_softliq.config_flow.create_session",
            return_value=session,
        ),
        patch(
            "custom_components.gruenbeck_softliq.config_flow.GruenbeckClient",
            return_value=fake,
        ) as factory,
    ):
        await validate_account(hass, "u", "p", on_tokens=saved.append)
    assert factory.call_args.kwargs["on_tokens"] == saved.append


async def test_takeover_when_the_old_entry_is_gone(hass):
    old = MockConfigEntry(
        domain=OLD_DOMAIN,
        data={CONF_USERNAME: "old@example.invalid", CONF_PASSWORD: "old-secret"},
    )
    old.add_to_hass(hass)
    result = await start(hass)
    assert result["type"] is FlowResultType.MENU
    await hass.config_entries.async_remove(old.entry_id)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "takeover"}
    )
    assert (
        result["type"] is FlowResultType.ABORT
        and result["reason"] == "old_integration_gone"
    )


async def test_reconfigure_shows_sign_in_errors(hass, entry):
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    with patch(VALIDATE, AsyncMock(side_effect=AuthError("x"))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], CREDS
        )
    assert result["step_id"] == "reconfigure" and result["errors"] == {
        "base": "invalid_auth"
    }
