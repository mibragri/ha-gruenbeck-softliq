"""One live session over the SignalR channel: connect, register, collect values, close.

No connection is held between sessions; the caller decides when the next one runs.
"""
from __future__ import annotations

from collections.abc import Callable
import contextlib
import json
import logging
import time
from typing import Any

import aiohttp

from .api import Api
from .const import HUB, LIVE_TARGETS, PRODUCTION, RECORD_SEPARATOR, USER_AGENT_APP, USER_AGENT_WS, WS_HANDSHAKE, WS_TYPE_CLOSE, WS_TYPE_INVOCATION, Endpoints
from .errors import CloudConnectionError, CloudResponseError, GruenbeckError, LiveNoDataError
from .transport import Transport

_LOGGER = logging.getLogger(__name__)
HANDSHAKE_TIMEOUT_S = 10.0
WS_HEADERS = {"Origin": "null", "Pragma": "no-cache", "Cache-Control": "no-cache", "User-Agent": USER_AGENT_WS}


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
    def __init__(
        self,
        session: aiohttp.ClientSession,
        transport: Transport,
        api: Api,
        endpoints: Endpoints = PRODUCTION,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session = session
        self._transport = transport
        self._api = api
        self._endpoints = endpoints
        self._clock = clock

    async def collect(self, device_id: str, serial: str, duration: float) -> dict[str, Any]:
        ws_token = await self._api.negotiate()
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
            raise CloudResponseError(answer.status, "live negotiate answer without connectionId")
        try:
            ws = await self._session.ws_connect(
                f"{self._endpoints.signalr_ws}/client/",
                params={"hub": HUB, "id": str(body["connectionId"]), "access_token": ws_token},
                headers=WS_HEADERS,  # no heartbeat: sessions last seconds; aiohttp re-arms its timer after close
            )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CloudConnectionError(f"live connection failed: {type(err).__name__}") from err

        values: dict[str, Any] = {}
        entered = False
        try:
            await ws.send_str(WS_HANDSHAKE)
            await self._await_handshake(ws)
            await self._api.realtime_enter(device_id)
            entered = True
            values.update(_without_id(await self._api.realtime_refresh(device_id)))
            deadline = self._clock() + duration
            while (remaining := deadline - self._clock()) > 0:
                try:
                    message = await ws.receive(timeout=remaining)
                except TimeoutError:
                    break
                if message.type != aiohttp.WSMsgType.TEXT:
                    break
                found, closed = parse_frames(message.data, serial)
                values.update(found)
                if closed:
                    break
        finally:
            if entered:
                with contextlib.suppress(GruenbeckError):
                    await self._api.realtime_leave(device_id)
            await ws.close()
        if not values:
            raise LiveNoDataError("the live session delivered no values")
        return values

    async def _await_handshake(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            message = await ws.receive(timeout=HANDSHAKE_TIMEOUT_S)
        except TimeoutError as err:
            raise CloudConnectionError("no answer to the live handshake") from err
        if message.type != aiohttp.WSMsgType.TEXT:
            raise CloudConnectionError("live channel closed during the handshake")
        first = message.data.split(RECORD_SEPARATOR, 1)[0] or "{}"
        try:
            answer = json.loads(first)
        except ValueError as err:
            raise CloudConnectionError("unreadable live handshake answer") from err
        if isinstance(answer, dict) and answer.get("error"):
            raise CloudConnectionError(f"live handshake refused: {answer['error']}")
