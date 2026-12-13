"""Grünbeck cloud client. Imports nothing from Home Assistant, so it can become a separate library unchanged."""

from collections.abc import Callable
from typing import Any

import aiohttp

from .api import Api
from .auth import Auth, TokenSet
from .const import MIN_REQUEST_GAP_S, PRODUCTION, Endpoints
from .errors import (
    AuthError,
    CloudConnectionError,
    CloudResponseError,
    GruenbeckError,
    LiveNoDataError,
    LiveStartError,
    LoginPageChangedError,
    RateLimitedError,
    TokenRejectedError,
    WriteError,
)
from .models import DailyUsage, DeviceError, SoftenerDevice
from .realtime import LiveSession
from .redact import REDACTED, mask, redact
from .transport import Transport

__all__ = [
    "PRODUCTION",
    "REDACTED",
    "AuthError",
    "CloudConnectionError",
    "CloudResponseError",
    "DailyUsage",
    "DeviceError",
    "Endpoints",
    "GruenbeckClient",
    "GruenbeckError",
    "LiveNoDataError",
    "LiveStartError",
    "LoginPageChangedError",
    "RateLimitedError",
    "SoftenerDevice",
    "TokenRejectedError",
    "TokenSet",
    "WriteError",
    "mask",
    "redact",
]


class GruenbeckClient:
    """Everything one account needs: transport, sign-in, REST and live sessions."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        *,
        tokens: TokenSet | None = None,
        on_tokens: Callable[[TokenSet], None] | None = None,
        endpoints: Endpoints = PRODUCTION,
        min_gap: float = MIN_REQUEST_GAP_S,
    ) -> None:
        """Build transport, sign-in, REST and live parts on one HTTP session."""
        transport = Transport(session, min_gap=min_gap)
        auth = Auth(
            transport,
            username,
            password,
            endpoints=endpoints,
            tokens=tokens,
            on_tokens=on_tokens,
        )
        self._api = Api(transport, auth, endpoints)
        self._live = LiveSession(transport, self._api, endpoints)

    async def devices(self) -> list[SoftenerDevice]:
        """Softeners of the account."""
        return await self._api.devices()

    async def device(self, device_id: str) -> SoftenerDevice:
        """One softener."""
        return await self._api.device(device_id)

    async def parameters(self, device_id: str) -> dict[str, Any]:
        """Settings of one softener."""
        return await self._api.parameters(device_id)

    async def salt_history(self, device_id: str) -> list[DailyUsage]:
        """Daily salt use (grams)."""
        return await self._api.salt_history(device_id)

    async def water_history(self, device_id: str) -> list[DailyUsage]:
        """Daily water use (litres)."""
        return await self._api.water_history(device_id)

    async def set_parameters(
        self, device_id: str, changes: dict[str, Any]
    ) -> dict[str, Any]:
        """Write settings; returns the values the device confirmed."""
        return await self._api.set_parameters(device_id, changes)

    async def regenerate(self, device_id: str) -> None:
        """Start a regeneration."""
        await self._api.regenerate(device_id)

    async def live(
        self, device_id: str, serial: str, duration: float
    ) -> dict[str, Any]:
        """Values of one live session of about duration seconds."""
        return await self._live.collect(device_id, serial, duration)

    def recent_responses(self) -> list[dict[str, Any]]:
        """The last REST answers, then the last live-session calls (without body), for diagnostics (not redacted here)."""
        return [*self._api.recent, *self._api.recent_live]
