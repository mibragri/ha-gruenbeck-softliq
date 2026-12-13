"""Diagnostics download. Everything personal or secret is redacted."""

from dataclasses import asdict
from datetime import date, datetime, time
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import GruenbeckConfigEntry
from .client import redact
from .const import CONF_DEVICE_ID, CONF_TOKENS

TO_REDACT = {CONF_USERNAME, CONF_PASSWORD, CONF_TOKENS, CONF_DEVICE_ID}
MIN_SECRET_LENGTH = 6  # shorter strings would replace parts of ordinary values; keys still redact them by name


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return value


def _diagnostic_response(response: dict[str, Any]) -> dict[str, Any]:
    """Replace text bodies before redaction without changing the client's record."""
    body = response["body"]
    if isinstance(body, str):
        return {**response, "body": f"<non-JSON text, {len(body)} characters>"}
    return response


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GruenbeckConfigEntry
) -> dict[str, Any]:
    """Diagnostics with personal data and secrets redacted."""
    coordinator = entry.runtime_data
    data = coordinator.data
    tokens = entry.data.get(CONF_TOKENS) or {}
    candidates = [
        data.device.serial,
        data.device.id,
        entry.data.get(CONF_USERNAME, ""),
        entry.data.get(CONF_PASSWORD, ""),
        str(tokens.get("access_token") or ""),
        str(tokens.get("refresh_token") or ""),
    ]
    secrets = [secret for secret in candidates if len(secret) >= MIN_SECRET_LENGTH]
    recent = [_diagnostic_response(r) for r in coordinator.client.recent_responses()]
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "device": redact(_plain(asdict(data.device)), secrets),
        "parameters": redact(data.parameters, secrets),
        "realtime": redact(data.realtime, secrets),
        "live": {
            "ok": data.live_ok,
            "last_live": _plain(data.last_live),
            "fault_since": _plain(data.live_fault_since),
        },
        "history_days": {
            "salt": len(data.salt_history),
            "water": len(data.water_history),
        },
        "recent_responses": redact(recent, secrets),
    }
