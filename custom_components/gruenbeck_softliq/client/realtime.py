"""One live session over the SignalR channel: connect, register, collect values, close.

No connection is held between sessions; the caller decides when the next one runs.
"""

import asyncio
from collections.abc import AsyncIterator
import contextlib
import json
import logging
from typing import Any

import aiohttp

from .api import Api
from .const import (
    HUB,
    LIVE_TARGETS,
    PRODUCTION,
    RECORD_SEPARATOR,
    USER_AGENT_APP,
    USER_AGENT_WS,
    WS_HANDSHAKE,
    WS_TYPE_CLOSE,
    WS_TYPE_INVOCATION,
    Endpoints,
)
from .errors import CloudConnectionError, CloudResponseError, LiveNoDataError
from .transport import Transport

_LOGGER = logging.getLogger(__name__)
HANDSHAKE_TIMEOUT_S = 10.0
CLOSE_TIMEOUT_S = 5.0
LEAVE_TIMEOUT_S = 30.0
WS_HEADERS = {
    "Origin": "null",
    "Pragma": "no-cache",
    "Cache-Control": "no-cache",
    "User-Agent": USER_AGENT_WS,
}


@contextlib.asynccontextmanager
async def _setup_bound(deadline: float) -> AsyncIterator[None]:
    """Bound a setup step by the session's setup deadline."""
    try:
        async with asyncio.timeout_at(deadline):
            yield
    except TimeoutError:
        # Every inner wait has its own handling, so a TimeoutError here is the setup running out of time.
        raise CloudConnectionError("live session setup took too long") from None


def _without_id(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if key != "id"}


def parse_frames(text: str, serial: str) -> tuple[dict[str, Any], bool]:
    """Values for this device from one WebSocket text message, and whether the server closed."""
    values: dict[str, Any] = {}
    closed = False
    for chunk in text.split(RECORD_SEPARATOR):
        if not chunk.strip():
            continue
        try:
            message = json.loads(chunk)
        except ValueError:
            _LOGGER.debug("Skipping a live frame that is not JSON")
            continue
        if not isinstance(message, dict):
            continue
        kind = message.get("type")
        if kind == WS_TYPE_CLOSE:
            closed = True
        elif kind == WS_TYPE_INVOCATION and message.get("target") in LIVE_TARGETS:
            for argument in message.get("arguments") or []:
                if isinstance(argument, dict) and argument.get("id") == serial:
                    values.update(_without_id(argument))
    return values, closed


class LiveSession:
    """Runs single live sessions over the SignalR channel."""

    def __init__(
        self,
        transport: Transport,
        api: Api,
        endpoints: Endpoints = PRODUCTION,
        margin: float = 30.0,
    ) -> None:
        """Use the given transport (and its HTTP session) and REST API."""
        self._transport = transport
        self._api = api
        self._endpoints = endpoints
        self._margin = margin

    async def collect(
        self, device_id: str, serial: str, duration: float
    ) -> dict[str, Any]:
        """Values pushed for this device during one session of about duration seconds.

        The setup (SignalR negotiate up to realtime/refresh) may take at most margin seconds. Collecting
        then runs for duration and returns what came. The API negotiate, which may renew the sign-in,
        and leave and close have their own bounds.
        """
        ws_token = await self._api.negotiate()
        setup_end = asyncio.get_running_loop().time() + self._margin
        async with _setup_bound(setup_end):
            ws = await self._connect(ws_token)
        values: dict[str, Any] = {}
        entered = False
        try:
            async with _setup_bound(setup_end):
                await ws.send_str(WS_HANDSHAKE)
                rest = await self._await_handshake(ws, HANDSHAKE_TIMEOUT_S)
                found, closed = parse_frames(rest, serial)
                values.update(found)
                await self._api.realtime_enter(device_id)
                entered = True
                values.update(_without_id(await self._api.realtime_refresh(device_id)))
            loop = asyncio.get_running_loop()
            deadline = loop.time() + duration
            while not closed and (remaining := deadline - loop.time()) > 0:
                try:
                    message = await ws.receive(timeout=remaining)
                except TimeoutError:
                    break
                if message.type != aiohttp.WSMsgType.TEXT:
                    _LOGGER.debug(
                        "Live channel ended with message type %s", message.type
                    )
                    break
                found, closed = parse_frames(message.data, serial)
                values.update(found)
        finally:
            try:
                if entered and not self._transport.session.closed:
                    try:
                        async with asyncio.timeout(LEAVE_TIMEOUT_S):
                            await self._api.realtime_leave(device_id)
                    except Exception as err:  # noqa: BLE001 - must not replace a cancellation or the real error
                        _LOGGER.debug(
                            "Leaving the live session failed: %s", type(err).__name__
                        )
            finally:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(CLOSE_TIMEOUT_S):
                        await ws.close()
        if not values:
            raise LiveNoDataError("the live session delivered no values")
        return values

    async def _connect(self, ws_token: str) -> aiohttp.ClientWebSocketResponse:
        """SignalR negotiate and the WebSocket connection."""
        answer = await self._transport.request(
            "POST",
            f"{self._endpoints.signalr}/client/negotiate",
            params={"hub": HUB},
            headers={
                "Authorization": f"Bearer {ws_token}",
                "Content-Type": "text/plain;charset=UTF-8",
                "Accept": "*/*",
                "User-Agent": USER_AGENT_APP,
            },
        )
        body = answer.json()
        if not isinstance(body, dict) or not body.get("connectionId"):
            raise CloudResponseError(
                answer.status, "live negotiate answer without connectionId"
            )
        try:
            # No heartbeat: a session is short (setup plus duration), and aiohttp re-arms its heartbeat timer after close.
            return await self._transport.session.ws_connect(
                f"{self._endpoints.signalr_ws}/client/",
                params={
                    "hub": HUB,
                    "id": str(body["connectionId"]),
                    "access_token": ws_token,
                },
                headers=WS_HEADERS,
            )
        except (aiohttp.ClientError, TimeoutError) as err:
            # from None: aiohttp's own error text can carry the URL with the access token
            raise CloudConnectionError(
                f"live connection failed: {type(err).__name__}"
            ) from None

    async def _await_handshake(
        self, ws: aiohttp.ClientWebSocketResponse, timeout: float
    ) -> str:
        """Wait for the handshake answer; return any frames that came in the same message."""
        try:
            message = await ws.receive(timeout=timeout)
        except TimeoutError as err:
            raise CloudConnectionError("no answer to the live handshake") from err
        if message.type != aiohttp.WSMsgType.TEXT:
            raise CloudConnectionError("live channel closed during the handshake")
        data: str = message.data
        first, _, rest = data.partition(RECORD_SEPARATOR)
        first = first or "{}"
        try:
            answer = json.loads(first)
        except ValueError as err:
            raise CloudConnectionError("unreadable live handshake answer") from err
        if isinstance(answer, dict) and answer.get("error"):
            raise CloudConnectionError(f"live handshake refused: {answer['error']}")
        return rest
