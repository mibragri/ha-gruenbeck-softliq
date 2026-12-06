"""A stand-in for the Grünbeck cloud: sign-in, REST API and live channel.

Used in process by the client tests and standalone by the podman check:
    python fake_cloud.py --port 8099 --no-cookie-check
All values come from tests/fixtures and are invented.
"""

import argparse
import base64
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import time
from typing import Any

from aiohttp import WSMsgType, web

FIXTURES = Path(__file__).parent / "fixtures"
AUTHORIZE_PATH = (
    "/a50d35c1-202f-4da7-aa87-76e51a3098c6/b2c_1a_signinup/oauth2/v2.0/authorize"
)
TENANT = "/tenant.example/B2C_1A_SignInUp"
POLICY = "B2C_1A_SignInUp"
CSRF = "csrf-fake"
CODE = "code-fake-123"
REDIRECT = "msal5a83cc16-ffb1-42e9-9859-9fbf07f36df8://auth"
WS_TOKEN = "ws-token-fake"
CONNECTION_ID = "conn-fake"
RS = "\x1e"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@dataclass
class FakeState:
    username: str = "owner@example.invalid"
    password: str = "correct-password"
    require_cookie: bool = True
    login_page_ok: bool = True
    refresh_ok: bool = True
    token_error_status: int | None = None
    realtime_enter_status: int = 200
    rate_limit_next: int = 0
    patch_mismatch: bool = False
    patch_error: bool = False
    patch_echo: dict[str, Any] = field(
        default_factory=dict
    )  # overrides values in the PATCH answer
    push_live: bool = True
    expires_in: int = 3600
    challenge: str = ""
    token_counter: int = 0
    access_tokens: set[str] = field(default_factory=set)
    refresh_tokens: set[str] = field(default_factory=set)
    calls: list[tuple[str, str]] = field(default_factory=list)
    password_seen_on: list[str] = field(default_factory=list)
    device: dict[str, Any] = field(default_factory=lambda: load("device.json"))
    parameters: dict[str, Any] = field(default_factory=lambda: load("parameters.json"))
    realtime: dict[str, Any] = field(default_factory=lambda: load("realtime.json"))
    sockets: list[web.WebSocketResponse] = field(default_factory=list)
    ws_reject: bool = False
    ws_silent: bool = False
    device_unavailable: bool = False  # every device path answers 503
    authorize_status: int = 200  # e.g. 503: the sign-in page is down
    self_asserted_status: int | None = (
        None  # e.g. 429: answered instead of checking the password
    )
    confirmed_status: int = (
        302  # e.g. 200: an interstitial page instead of the redirect
    )
    token_text: str | None = None  # a non-JSON answer to the code exchange
    overrides: dict[str, tuple[int, str]] = field(
        default_factory=dict
    )  # path -> (status, body), answered as is
    handshake: str = (
        "{}" + RS
    )  # the live channel's answer to the handshake, plus any frames in the same message
    close_after_handshake: bool = False
    close_after_enter: bool = False

    def issue_tokens(self) -> dict[str, Any]:
        self.token_counter += 1
        access, refresh = (
            f"access-{self.token_counter}",
            f"refresh-{self.token_counter}",
        )
        self.access_tokens.add(access)
        self.refresh_tokens.add(refresh)
        now = int(time.time())
        return {
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "Bearer",
            "not_before": now,
            "expires_in": self.expires_in,
            "expires_on": now + self.expires_in,
        }


STATE_KEY = web.AppKey("state", FakeState)


def _state(request: web.Request) -> FakeState:
    return request.app[STATE_KEY]


@web.middleware
async def record(request: web.Request, handler):
    state = _state(request)
    state.calls.append((request.method, request.path))
    seen = state.password in request.query_string
    if request.can_read_body:
        seen = seen or state.password in await request.text()
    if seen:
        state.password_seen_on.append(request.path)
    if request.path in state.overrides:
        status, text = state.overrides[request.path]
        return web.Response(status=status, text=text, content_type="application/json")
    if request.path.startswith("/api/"):
        if state.rate_limit_next > 0:
            state.rate_limit_next -= 1
            return web.Response(status=429, headers={"Retry-After": "1"})
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in state.access_tokens:
            return web.json_response({"error": "unauthorized"}, status=401)
    return await handler(request)


async def authorize(request: web.Request) -> web.Response:
    state = _state(request)
    state.challenge = request.query.get("code_challenge", "")
    if state.authorize_status != 200:
        return web.Response(status=state.authorize_status, text="unavailable")
    if not state.login_page_ok:
        return web.Response(
            text="<html><body>maintenance</body></html>", content_type="text/html"
        )
    settings = (
        '{"csrf":"%s","transId":"StateProperties=fake","sanitizerPolicy":sanitize,'
        '"hosts":{"tenant":"%s","policy":"%s"}}' % (CSRF, TENANT, POLICY)
    )
    resp = web.Response(
        text=f"<html><script>\nvar SETTINGS = {settings};\n</script></html>",
        content_type="text/html",
    )
    resp.set_cookie("x-ms-cpim-trans", "trans-fake")
    return resp


async def self_asserted(request: web.Request) -> web.Response:
    state = _state(request)
    if state.self_asserted_status is not None:
        return web.Response(
            status=state.self_asserted_status, headers={"Retry-After": "1"}
        )
    if request.headers.get("X-CSRF-TOKEN") != CSRF:
        return web.Response(status=403)
    if state.require_cookie and "x-ms-cpim-trans" not in request.cookies:
        return web.Response(status=400, text="missing cookie")
    form = await request.post()
    if (
        form.get("signInName") == state.username
        and form.get("password") == state.password
    ):
        return web.Response(text='{"status":"200"}', content_type="application/json")
    return web.Response(
        text='{"status":"400","errorCode":"AADB2C90225","message":"wrong"}',
        content_type="application/json",
    )


async def confirmed(request: web.Request) -> web.Response:
    if _state(request).confirmed_status != 302:
        return web.Response(
            status=_state(request).confirmed_status,
            text="<html>accept the new terms</html>",
            content_type="text/html",
        )
    body = (
        '<html><body>Object moved to <a href="msal5a83cc16-ffb1-42e9-9859-9fbf07f36df8%3a%2f%2fauth'
        f'%3fstate%3dfake%26code%3d{CODE}">here</a>.</body></html>'
    )
    return web.Response(
        status=302,
        headers={"Location": f"{REDIRECT}?state=fake&code={CODE}"},
        text=body,
        content_type="text/html",
    )


async def token(request: web.Request) -> web.Response:
    state = _state(request)
    form = await request.post()
    if state.token_error_status is not None:
        return web.json_response({"error": "server"}, status=state.token_error_status)
    grant = form.get("grant_type")
    if grant == "authorization_code" and state.token_text is not None:
        return web.Response(text=state.token_text, content_type="text/html")
    if grant == "authorization_code":
        verifier = str(form.get("code_verifier", ""))
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        if form.get("code") != CODE or expected != state.challenge:
            return web.json_response({"error": "invalid_grant"}, status=400)
        return web.json_response(state.issue_tokens())
    if grant == "refresh_token":
        if state.refresh_ok and form.get("refresh_token") in state.refresh_tokens:
            return web.json_response(state.issue_tokens())
        return web.json_response(
            {"error": "invalid_grant", "error_description": "expired"}, status=400
        )
    return web.json_response({"error": "unsupported_grant_type"}, status=400)


def _device_state(request: web.Request) -> FakeState:
    state = _state(request)
    if request.match_info["device_id"] != state.device["id"]:
        raise web.HTTPNotFound()
    if state.device_unavailable:
        raise web.HTTPServiceUnavailable()
    return state


async def devices(request):
    return web.json_response([_state(request).device])


async def device(request):
    return web.json_response(_device_state(request).device)


async def parameters(request):
    return web.json_response(_device_state(request).parameters)


async def patch_parameters(request):
    state = _device_state(request)
    changes = await request.json()
    if state.patch_error:
        return web.json_response(
            {"error": {"type": "InvalidParameterValue"}}, status=500
        )
    if not state.patch_mismatch:
        state.parameters.update(changes)
    return web.json_response({**state.parameters, **state.patch_echo})


async def salt(request):
    _device_state(request)
    return web.json_response(load("salt.json"))


async def water(request):
    _device_state(request)
    return web.json_response(load("water.json"))


async def regenerate(request):
    _device_state(request)
    return web.Response(status=202)


async def realtime_enter(request):
    state = _device_state(request)
    if state.realtime_enter_status != 200:
        return web.Response(
            status=state.realtime_enter_status, text="device not reachable"
        )
    if state.push_live:
        message = (
            json.dumps(
                {
                    "type": 1,
                    "target": "SendMessageToDevice",
                    "arguments": [
                        {"id": state.device["serialNumber"], **state.realtime}
                    ],
                }
            )
            + RS
        )
        for ws in list(state.sockets):
            if not ws.closed:
                await ws.send_str(message)
    if state.close_after_enter:
        for ws in list(state.sockets):
            await ws.close()
    return web.Response(status=202)


async def realtime_refresh(request):
    _device_state(request)
    return web.Response(status=200, text="")


async def realtime_leave(request):
    _device_state(request)
    return web.Response(status=200)


async def negotiate(request):
    return web.json_response(
        {
            "url": "https://signalr.example/client/?hub=gruenbeck",
            "accessToken": WS_TOKEN,
        }
    )


async def client_negotiate(request):
    if (
        request.headers.get("Authorization") != f"Bearer {WS_TOKEN}"
        or request.query.get("hub") != "gruenbeck"
    ):
        return web.Response(status=401)
    return web.json_response({"connectionId": CONNECTION_ID, "availableTransports": []})


async def client_ws(request):
    state = _state(request)
    if (
        state.ws_reject
        or request.query.get("access_token") != WS_TOKEN
        or request.query.get("id") != CONNECTION_ID
    ):
        return web.Response(status=401)
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    first = await ws.receive()
    if first.type != WSMsgType.TEXT or '"protocol":"json"' not in first.data:
        await ws.close()
        return ws
    state.sockets.append(ws)
    if state.close_after_handshake:
        state.sockets.remove(ws)
        await ws.close()
        return ws
    if not state.ws_silent:
        await ws.send_str(state.handshake)
    try:
        async for _msg in ws:
            pass
    finally:
        state.sockets.remove(ws)
    return ws


async def _close_sockets(app: web.Application) -> None:
    for ws in list(app[STATE_KEY].sockets):
        await ws.close()


def make_app(state: FakeState | None = None) -> web.Application:
    app = web.Application(middlewares=[record])
    app[STATE_KEY] = state or FakeState()
    app.on_shutdown.append(_close_sockets)
    r = app.router
    r.add_get(AUTHORIZE_PATH, authorize)
    r.add_post(f"{TENANT}/SelfAsserted", self_asserted)
    r.add_get(f"{TENANT}/api/CombinedSigninAndSignup/confirmed", confirmed)
    r.add_post(f"{TENANT}/oauth2/v2.0/token", token)
    r.add_get("/api/devices", devices)
    r.add_get("/api/devices/{device_id:.+}/", device)
    r.add_get("/api/devices/{device_id:.+}/parameters", parameters)
    r.add_patch("/api/devices/{device_id:.+}/parameters", patch_parameters)
    r.add_get("/api/devices/{device_id:.+}/measurements/salt", salt)
    r.add_get("/api/devices/{device_id:.+}/measurements/water", water)
    r.add_post("/api/devices/{device_id:.+}/regenerate", regenerate)
    r.add_post("/api/devices/{device_id:.+}/realtime/enter", realtime_enter)
    r.add_post("/api/devices/{device_id:.+}/realtime/refresh", realtime_refresh)
    r.add_post("/api/devices/{device_id:.+}/realtime/leave", realtime_leave)
    r.add_get("/api/realtime/negotiate", negotiate)
    r.add_post("/client/negotiate", client_negotiate)
    r.add_get("/client/", client_ws)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument(
        "--no-cookie-check",
        action="store_true",
        help="for clients that drop cookies from IP hosts",
    )
    args = parser.parse_args()
    web.run_app(
        make_app(FakeState(require_cookie=not args.no_cookie_check)),
        host="127.0.0.1",
        port=args.port,
    )


if __name__ == "__main__":
    main()
