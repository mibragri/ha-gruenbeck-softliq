"""Remove personal data and secrets before anything is shown or exported."""

from collections.abc import Iterable
from typing import Any

REDACTED = "**REDACTED**"
# Normalised names: lower case, underscores removed.
SENSITIVE_KEYS = frozenset(
    {
        "accesstoken",
        "refreshtoken",
        "idtoken",
        "password",
        "signinname",
        "username",
        "name",
        "email",
        "serialnumber",
        "serial",
        "id",
        "connectionid",
        "pmailadress",
        "pname",
        "ptelnr",
    }
)


def mask(text: str, secrets: Iterable[str], replacement: str) -> str:
    """Replace every non-empty secret in text, longest first, so no part of a longer one is left."""
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        text = text.replace(secret, replacement)
    return text


def redact(obj: Any, secrets: Iterable[str] = ()) -> Any:
    """Replace sensitive keys and every occurrence of the given secret strings (also in keys)."""
    known = tuple(secrets)

    def scrub(text: str) -> str:
        return mask(text, known, REDACTED)

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                (scrub(k) if isinstance(k, str) else k): (
                    REDACTED
                    if isinstance(k, str)
                    and k.lower().replace("_", "") in SENSITIVE_KEYS
                    else walk(v)
                )
                for k, v in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [walk(v) for v in value]
        if isinstance(value, str):
            return scrub(value)
        return value

    return walk(obj)
