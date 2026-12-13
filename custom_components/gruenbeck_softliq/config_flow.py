"""Config flow: credentials or takeover from gruenbeck_cloud, device choice, reauth, reconfigure.

The takeover copies email and password from the other integration's entry inside Home Assistant.
Nothing leaves Home Assistant, and the password is never shown or pre-filled.
"""

from collections.abc import Callable
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import AbortFlow

from . import create_session
from .client import (
    AuthError,
    GruenbeckClient,
    GruenbeckError,
    LoginPageChangedError,
    SoftenerDevice,
    TokenRejectedError,
    TokenSet,
)
from .const import CONF_DEVICE_ID, CONF_TOKENS, DOMAIN, OLD_DOMAIN

_LOGGER = logging.getLogger(__name__)
# Form schemas stay voluptuous: HA 2026.10 types them as probatio.Schema, but takes voluptuous at
# runtime, and the minimum HA 2026.3 is not known to ship probatio. Hence the arg-type ignores below.
CREDENTIALS_SCHEMA = vol.Schema(
    {vol.Required(CONF_USERNAME): str, vol.Required(CONF_PASSWORD): str}
)


async def validate_account(
    hass: HomeAssistant,
    username: str,
    password: str,
    *,
    on_tokens: Callable[[TokenSet], None] | None = None,
    entry: ConfigEntry | None = None,
) -> list[SoftenerDevice]:
    """Sign in once, list the softeners and verify access to an existing entry's device."""
    session = create_session(hass, auto_cleanup=False)
    try:
        client = GruenbeckClient(session, username, password, on_tokens=on_tokens)
        devices = await client.devices()
        if entry is not None and devices:
            if entry.unique_id not in {d.id for d in devices}:
                raise AbortFlow("wrong_account")
            await client.device(entry.data[CONF_DEVICE_ID])
        return devices
    finally:
        session.detach()


class GruenbeckSoftliqConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow of the integration."""

    VERSION = 1

    def __init__(self) -> None:
        """Start without an account."""
        self._username = ""
        self._password = ""
        self._devices: list[SoftenerDevice] = []
        # Kept in the entry, so setup needs no second sign-in.
        self._tokens: dict[str, Any] | None = None

    def _old_entries(self) -> list[ConfigEntry]:
        return [
            e
            for e in self.hass.config_entries.async_entries(OLD_DOMAIN)
            if e.data.get(CONF_USERNAME) and e.data.get(CONF_PASSWORD)
        ]

    async def _try_login(
        self, username: str, password: str, *, entry: ConfigEntry | None = None
    ) -> dict[str, str]:
        tokens: list[TokenSet] = []
        try:
            devices = await validate_account(
                self.hass, username, password, on_tokens=tokens.append, entry=entry
            )
        except AbortFlow:
            raise
        except TokenRejectedError:
            return {"base": "access_denied"}
        except AuthError:
            return {"base": "invalid_auth"}
        except LoginPageChangedError:
            return {"base": "login_page_changed"}
        except GruenbeckError:
            return {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error while signing in")
            return {"base": "unknown"}
        if not devices:
            return {"base": "no_devices"}
        self._username, self._password, self._devices = username, password, devices
        self._tokens = tokens[-1].as_dict() if tokens else None
        return {}

    def _credentials_form(
        self, errors: dict[str, str], username: str = ""
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="credentials",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA,  # type: ignore[arg-type]
                {CONF_USERNAME: username} if username else {},
            ),
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the takeover if the older integration is set up, else ask for credentials."""
        if self._old_entries():
            return self.async_show_menu(
                step_id="user", menu_options=["takeover", "credentials"]
            )
        return await self.async_step_credentials()

    async def async_step_takeover(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sign in with the account of the older integration."""
        old = self._old_entries()
        if not old:
            return self.async_abort(reason="old_integration_gone")
        username, password = old[0].data[CONF_USERNAME], old[0].data[CONF_PASSWORD]
        errors = await self._try_login(username, password)
        if errors:
            return self._credentials_form(errors, username)
        return await self.async_step_device()

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for email address and password."""
        if user_input is None:
            return self._credentials_form({})
        errors = await self._try_login(
            user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
        )
        if errors:
            return self._credentials_form(errors, user_input[CONF_USERNAME])
        return await self.async_step_device()

    async def async_step_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the softener if the account has more than one."""
        if len(self._devices) == 1:
            return await self._create(self._devices[0])
        if user_input is not None:
            chosen = next(
                d for d in self._devices if d.id == user_input[CONF_DEVICE_ID]
            )
            return await self._create(chosen)
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(  # type: ignore[arg-type]
                {
                    vol.Required(CONF_DEVICE_ID): vol.In(
                        {d.id: d.name for d in self._devices}
                    )
                }
            ),
        )

    async def _create(self, device: SoftenerDevice) -> ConfigFlowResult:
        await self.async_set_unique_id(device.id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=device.name,
            data={
                CONF_USERNAME: self._username,
                CONF_PASSWORD: self._password,
                CONF_DEVICE_ID: device.id,
                CONF_TOKENS: self._tokens,
            },
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Start a new sign-in after the stored one was rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the current password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._try_login(
                entry.data[CONF_USERNAME], user_input[CONF_PASSWORD], entry=entry
            )
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_TOKENS: self._tokens,
                    },
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),  # type: ignore[arg-type]
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change email address and password."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._try_login(
                user_input[CONF_USERNAME], user_input[CONF_PASSWORD], entry=entry
            )
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_TOKENS: self._tokens,
                    },
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA,  # type: ignore[arg-type]
                {CONF_USERNAME: entry.data[CONF_USERNAME]},
            ),
            errors=errors,
        )
