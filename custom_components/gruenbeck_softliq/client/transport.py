"""HTTP access to the cloud: one request at a time, a minimum gap, 429 handling."""

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
import json
import logging
import re
import time
from typing import Any

import aiohttp
from yarl import URL

from .const import MIN_REQUEST_GAP_S, REQUEST_TIMEOUT_S
from .errors import CloudConnectionError, CloudResponseError, RateLimitedError

_LOGGER = logging.getLogger(__name__)
MAX_RETRY_AFTER_S = 300.0
MAX_BODY_BYTES = 4_000_000


@dataclass(frozen=True)
class Response:
    """Status, headers (case-insensitive) and body text of one answer."""

    status: int
    headers: Mapping[str, str]
    text: str

    def json(self) -> Any:
        """Body parsed as JSON; empty body is None."""
        if not self.text:
            return None
        try:
            return json.loads(self.text)
        except ValueError as err:
            raise CloudResponseError(self.status, "response is not JSON") from err


def safe_path(url: str, secrets: Iterable[str] = ()) -> str:
    """URL path with the device id masked, safe for logs and errors.

    Every given secret (the full device id, which may contain "/") is replaced first;
    then the segment after /devices/ is masked in case no id was given.
    """
    path = URL(url).path
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        path = path.replace(secret, "<device>")
    return re.sub(r"(/devices/)[^/]+", r"\1<device>", path)


def retry_after_seconds(headers: Mapping[str, str]) -> float:
    """Seconds to wait after a 429, clamped to 1..300 s."""
    try:
        value = float(headers.get("Retry-After", "5"))
    except ValueError:
        value = 5.0
    return min(max(value, 1.0), MAX_RETRY_AFTER_S)


class Transport:
    """Serializes all HTTP requests of one account. Logs method, path and status only."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        min_gap: float = MIN_REQUEST_GAP_S,
        timeout: float = REQUEST_TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """Use the given HTTP session; clock and sleep are replaceable for tests."""
        self.session = session
        self._min_gap = min_gap
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._last: float | None = None

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, str] | None = None,
        data: Any = None,
        json_body: Any = None,
        allow_redirects: bool = False,
        ok: tuple[int, ...] = (200,),
        secrets: Iterable[str] = (),
        retry_429: bool = True,
    ) -> Response:
        """Send one request; retry once after a 429 (unless retry_429 is False); raise on any status not in ok.

        secrets are masked in the path used for logs and error messages (e.g. the device id).
        """
        path = safe_path(url, secrets)
        async with self._lock:
            response = await self._send(
                method, url, path, headers, params, data, json_body, allow_redirects
            )
            if response.status == 429 and retry_429:
                await self._sleep(retry_after_seconds(response.headers))
                response = await self._send(
                    method, url, path, headers, params, data, json_body, allow_redirects
                )
        if response.status == 429:
            raise RateLimitedError(429, f"{method} {path} rate limited")
        if response.status not in ok:
            raise CloudResponseError(
                response.status, f"{method} {path} returned {response.status}"
            )
        return response

    async def _send(
        self,
        method: str,
        url: str,
        path: str,
        headers: Mapping[str, str] | None,
        params: Mapping[str, str] | None,
        data: Any,
        json_body: Any,
        allow_redirects: bool,
    ) -> Response:
        if self._last is not None:
            wait = self._min_gap - (self._clock() - self._last)
            if wait > 0:
                await self._sleep(wait)
        try:
            async with self.session.request(
                method,
                url,
                headers=headers,
                params=params,
                data=data,
                json=json_body,
                allow_redirects=allow_redirects,
                timeout=self._timeout,
            ) as resp:
                text = await self._read_text(resp, method, path)
                response = Response(resp.status, resp.headers.copy(), text)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CloudConnectionError(
                f"{method} {path}: {type(err).__name__}"
            ) from err
        finally:
            self._last = self._clock()
        _LOGGER.debug("%s %s -> %s", method, path, response.status)
        return response

    @staticmethod
    async def _read_text(resp: aiohttp.ClientResponse, method: str, path: str) -> str:
        """Body as text, at most MAX_BODY_BYTES (content.read(n) may return less than n, so read in chunks)."""
        chunks: list[bytes] = []
        size = 0
        async for chunk in resp.content.iter_any():
            size += len(chunk)
            if size > MAX_BODY_BYTES:
                raise CloudResponseError(
                    resp.status, f"{method} {path} answer too large"
                )
            chunks.append(chunk)
        try:
            return b"".join(chunks).decode(resp.charset or "utf-8")
        except (UnicodeDecodeError, LookupError) as err:
            raise CloudResponseError(
                resp.status, f"{method} {path} body is not valid text"
            ) from err
