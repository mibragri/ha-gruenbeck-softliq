"""Remove personal data and secrets before anything is shown or exported."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

REDACTED = "**REDACTED**"
SENSITIVE_KEYS = frozenset({
    "access_token", "refresh_token", "accessToken", "id_token", "password", "signInName",
    "username", "email", "serialNumber", "serial", "serial_number", "id", "connectionId",
    "pmailadress", "pname", "ptelnr",
})


def redact(obj: Any, secrets: Iterable[str] = ()) -> Any:
    """Replace sensitive keys and every occurrence of the given secret strings."""
    known = [s for s in secrets if s]

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: (REDACTED if k in SENSITIVE_KEYS else walk(v)) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [walk(v) for v in value]
        if isinstance(value, str):
            for secret in known:
                value = value.replace(secret, REDACTED)
        return value

    return walk(obj)
