"""REST calls to the Grünbeck cloud API."""

from collections import deque
import json
from typing import Any, NamedTuple

from .auth import Auth
from .const import API_VERSION, PRODUCTION, USER_AGENT_APP, Endpoints
from .errors import CloudResponseError, LiveStartError, WriteError
from .models import DailyUsage, SoftenerDevice, parse_hhmm, parse_history
from .transport import Transport, safe_path

API_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "de-de",
    "User-Agent": USER_AGENT_APP,
    "cache-control": "no-cache",
}
RECENT_RESPONSES = 20


class Answer(NamedTuple):
    """Status and body of one API answer, parsed once."""

    status: int
    # JSON; None when empty; else the text cut to 500 characters
    body: Any
    is_json: bool

    @classmethod
    def parse(cls, status: int, text: str) -> Answer:
        """Parse the body text."""
        try:
            return cls(status, json.loads(text) if text else None, True)
        except ValueError:
            return cls(status, text[:500], False)

    @property
    def json(self) -> Any:
        """The body for callers that need JSON; a maintenance or error page raises."""
        if not self.is_json:
            raise CloudResponseError(self.status, "response is not JSON")
        return self.body


def same_value(sent: Any, echoed: Any) -> bool:
    """Whether the device's read-back means the value that was written.

    Booleans compare strictly, numbers numerically (1 == 1.0), "HH:MM" strings as times ("2:00" == "02:00").
    """
    if isinstance(sent, bool) or isinstance(echoed, bool):
        return type(sent) is type(echoed) and sent == echoed
    if isinstance(sent, (int, float)) and isinstance(echoed, (int, float)):
        return sent == echoed
    if isinstance(sent, str) and isinstance(echoed, str):
        sent_time, echoed_time = parse_hhmm(sent), parse_hhmm(echoed)
        if sent_time is not None and echoed_time is not None:
            return sent_time == echoed_time
    return bool(sent == echoed)


class Api:
    """REST calls to the cloud API; renews the token once after a 401."""

    def __init__(
        self, transport: Transport, auth: Auth, endpoints: Endpoints = PRODUCTION
    ) -> None:
        """Use the given transport and sign-in."""
        self._transport = transport
        self._auth = auth
        self._base = endpoints.api
        # REST answers with their bodies; live-session calls in their own ring, so frequent sessions
        # cannot push the device and parameter answers out of the diagnostics.
        self.recent: deque[dict[str, Any]] = deque(maxlen=RECENT_RESPONSES)
        self.recent_live: deque[dict[str, Any]] = deque(maxlen=RECENT_RESPONSES)

    async def _call(
        self,
        method: str,
        path: str,
        *,
        device_id: str = "",
        json_body: Any = None,
        ok: tuple[int, ...] = (200,),
        live: bool = False,
    ) -> Answer:
        """device_id is the id inside path; errors and logs mask all of it, even when it contains "/".

        A 401 renews the token once and repeats the call. Live-session calls are recorded without body.
        """
        secrets = (device_id,) if device_id else ()
        answer = await self._send(method, path, secrets, json_body, ok, live)
        if answer.status == 401:
            self._auth.invalidate()
            answer = await self._send(method, path, secrets, json_body, ok, live)
        if answer.status == 401:
            raise CloudResponseError(
                401,
                f"{method} {safe_path(self._base + path, secrets)} unauthorized after token refresh",
            )
        return answer

    async def _send(
        self,
        method: str,
        path: str,
        secrets: tuple[str, ...],
        json_body: Any,
        ok: tuple[int, ...],
        live: bool,
    ) -> Answer:
        token = await self._auth.access_token()
        ring = self.recent_live if live else self.recent
        try:
            response = await self._transport.request(
                method,
                self._base + path,
                params={"api-version": API_VERSION},
                headers={**API_HEADERS, "Authorization": f"Bearer {token}"},
                json_body=json_body,
                ok=(*ok, 401),
                secrets=secrets,
            )
        except CloudResponseError as err:
            ring.append(
                {"method": method, "path": path, "status": err.status, "body": None}
            )
            raise
        answer = Answer.parse(response.status, response.text)
        ring.append(
            {
                "method": method,
                "path": path,
                "status": answer.status,
                "body": None if live else answer.body,
            }
        )
        return answer

    async def devices(self) -> list[SoftenerDevice]:
        """Softeners of the account (other device types are left out)."""
        data = (await self._call("GET", "/api/devices")).json
        if not isinstance(data, list):
            raise CloudResponseError(200, "device list is not a list")
        return [
            SoftenerDevice.from_json(item)
            for item in data
            if isinstance(item, dict) and "soft" in str(item.get("series", "")).lower()
        ]

    async def device(self, device_id: str) -> SoftenerDevice:
        """One softener; refuses an answer for another device."""
        device = SoftenerDevice.from_json(
            (
                await self._call(
                    "GET", f"/api/devices/{device_id}/", device_id=device_id
                )
            ).json
        )
        if device.id != device_id:
            raise CloudResponseError(200, "the cloud answered for a different device")
        return device

    async def parameters(self, device_id: str) -> dict[str, Any]:
        """Settings of one softener."""
        data = (
            await self._call(
                "GET", f"/api/devices/{device_id}/parameters", device_id=device_id
            )
        ).json
        if not isinstance(data, dict):
            raise CloudResponseError(200, "parameters are not an object")
        return data

    async def salt_history(self, device_id: str) -> list[DailyUsage]:
        """Daily salt use."""
        return parse_history(
            (
                await self._call(
                    "GET",
                    f"/api/devices/{device_id}/measurements/salt",
                    device_id=device_id,
                )
            ).json
        )

    async def water_history(self, device_id: str) -> list[DailyUsage]:
        """Daily water use."""
        return parse_history(
            (
                await self._call(
                    "GET",
                    f"/api/devices/{device_id}/measurements/water",
                    device_id=device_id,
                )
            ).json
        )

    async def set_parameters(
        self, device_id: str, changes: dict[str, Any]
    ) -> dict[str, Any]:
        """Write and check that the answer reports every changed value."""
        status, body, _ = await self._call(
            "PATCH",
            f"/api/devices/{device_id}/parameters",
            device_id=device_id,
            json_body=changes,
            ok=(200, 500),
        )
        if status != 200 or not isinstance(body, dict) or "error" in body:
            error = body.get("error") if isinstance(body, dict) else None
            reason = (
                error.get("type", "unknown")
                if isinstance(error, dict)
                else f"HTTP {status}"
            )
            raise WriteError(f"the cloud refused {sorted(changes)}: {reason}")
        for key, value in changes.items():
            if not same_value(value, body.get(key)):
                raise WriteError(
                    f"the device reports {key}={body.get(key)!r} instead of {value!r}"
                )
        return body

    async def regenerate(self, device_id: str) -> None:
        """Start a regeneration."""
        await self._call(
            "POST",
            f"/api/devices/{device_id}/regenerate",
            device_id=device_id,
            json_body={},
            ok=(200, 202),
        )

    async def realtime_enter(self, device_id: str) -> None:
        """Ask the device to send live values; a 5xx is a LiveStartError."""
        try:
            await self._call(
                "POST",
                f"/api/devices/{device_id}/realtime/enter",
                device_id=device_id,
                ok=(200, 202),
                live=True,
            )
        except CloudResponseError as err:
            if err.status >= 500:
                raise LiveStartError(err.status, str(err)) from err
            raise

    async def realtime_refresh(self, device_id: str) -> dict[str, Any]:
        """Ask for current values; returns them if the answer carries any."""
        body = (
            await self._call(
                "POST",
                f"/api/devices/{device_id}/realtime/refresh",
                device_id=device_id,
                ok=(200, 202),
                live=True,
            )
        ).body
        return body if isinstance(body, dict) else {}

    async def realtime_leave(self, device_id: str) -> None:
        """End the live values of the device."""
        await self._call(
            "POST",
            f"/api/devices/{device_id}/realtime/leave",
            device_id=device_id,
            ok=(200, 202),
            live=True,
        )

    async def negotiate(self) -> str:
        """Access token for the live channel."""
        body = (await self._call("GET", "/api/realtime/negotiate", live=True)).json
        if not isinstance(body, dict) or not body.get("accessToken"):
            raise CloudResponseError(200, "negotiate answer without accessToken")
        return str(body["accessToken"])
