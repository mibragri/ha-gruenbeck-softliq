"""Transport: serialized requests, minimum gap, 429 handling, error mapping."""

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
import pytest

from custom_components.gruenbeck_softliq.client.errors import (
    CloudConnectionError,
    CloudResponseError,
    RateLimitedError,
)
from custom_components.gruenbeck_softliq.client.transport import (
    Response,
    Transport,
    retry_after_seconds,
    safe_path,
)


@pytest.fixture
async def server():
    hits = {"limited": 0}

    async def ok(request):
        return web.json_response({"a": 1})

    async def boom(request):
        return web.Response(status=503, text="down")

    async def limited(request):
        hits["limited"] += 1
        if hits["limited"] == 1:
            return web.Response(status=429, headers={"Retry-After": "2"})
        return web.json_response({"ok": True})

    async def always(request):
        return web.Response(status=429, headers={"Retry-After": "1"})

    async def device(request):
        return web.Response(status=503, text="down")

    async def badtext(request):
        return web.Response(
            body=b"\xff\xfe\xfa", content_type="text/plain", charset="utf-8"
        )

    async def huge(request):
        return web.Response(body=b"x" * 5_000_000, content_type="text/plain")

    async def big(request):
        return web.Response(body=b"y" * 1_500_000, content_type="text/plain")

    async def latin(request):
        return web.Response(
            body="Grünbeck".encode("latin-1"),
            content_type="text/plain",
            charset="latin-1",
        )

    app = web.Application()
    app.router.add_get("/huge", huge)
    app.router.add_get("/big", big)
    app.router.add_get("/latin", latin)
    app.router.add_get("/api/devices/{id}/x", device)
    app.router.add_get("/badtext", badtext)
    app.router.add_get("/ok", ok)
    app.router.add_get("/boom", boom)
    app.router.add_get("/limited", limited)
    app.router.add_get("/always", always)
    srv = TestServer(app)
    await srv.start_server()
    yield srv
    await srv.close()


@pytest.fixture
async def session():
    async with ClientSession() as s:
        yield s


def make(session, sleeps, now=None, min_gap=0.0):
    async def fake_sleep(seconds):
        sleeps.append(seconds)

    clock = (lambda: now[0]) if now is not None else None
    kwargs = {"min_gap": min_gap, "sleep": fake_sleep}
    if clock:
        kwargs["clock"] = clock
    return Transport(session, **kwargs)


async def test_returns_json(server, session):
    response = await make(session, []).request("GET", str(server.make_url("/ok")))
    assert response.status == 200
    assert response.json() == {"a": 1}


async def test_unexpected_status_raises(server, session):
    with pytest.raises(CloudResponseError) as err:
        await make(session, []).request("GET", str(server.make_url("/boom")))
    assert err.value.status == 503


async def test_expected_status_passes(server, session):
    response = await make(session, []).request(
        "GET", str(server.make_url("/boom")), ok=(503,)
    )
    assert response.text == "down"


async def test_429_waits_retry_after_once(server, session):
    sleeps = []
    response = await make(session, sleeps).request(
        "GET", str(server.make_url("/limited"))
    )
    assert response.json() == {"ok": True}
    assert 2.0 in sleeps


async def test_second_429_raises(server, session):
    with pytest.raises(RateLimitedError):
        await make(session, []).request("GET", str(server.make_url("/always")))


async def test_429_without_retry_raises_at_once(server, session):
    sleeps = []
    with pytest.raises(RateLimitedError):
        await make(session, sleeps).request(
            "GET", str(server.make_url("/limited")), retry_429=False
        )
    assert sleeps == []


async def test_connection_error(session):
    with pytest.raises(CloudConnectionError):
        await make(session, []).request("GET", "http://127.0.0.1:9/")


async def test_minimum_gap_between_requests(server, session):
    sleeps, now = [], [100.0]
    transport = make(session, sleeps, now=now, min_gap=1.0)
    await transport.request("GET", str(server.make_url("/ok")))
    await transport.request("GET", str(server.make_url("/ok")))
    assert sleeps == [1.0]


def test_retry_after_is_clamped():
    assert retry_after_seconds({"Retry-After": "0"}) == 1.0
    assert retry_after_seconds({"Retry-After": "9999"}) == 300.0
    assert retry_after_seconds({"Retry-After": "soon"}) == 5.0
    assert retry_after_seconds({}) == 5.0


async def test_error_message_hides_device_id(server, session):
    with pytest.raises(CloudResponseError) as err:
        await make(session, []).request(
            "GET", str(server.make_url("/api/devices/SN123/x"))
        )
    assert "/api/devices/<device>/x" in str(err.value)
    assert "SN123" not in str(err.value)


async def test_undecodable_body_raises(server, session):
    with pytest.raises(CloudResponseError):
        await make(session, []).request("GET", str(server.make_url("/badtext")))


def test_safe_path():
    assert safe_path("https://h/api/devices/SN123/x?a=1") == "/api/devices/<device>/x"
    assert safe_path("https://h/api/other") == "/api/other"
    assert (
        safe_path("https://h/api/devices/softliQ.D/SN1/x", ("softliQ.D/SN1",))
        == "/api/devices/<device>/x"
    )


async def test_oversized_body_is_refused(server, session):
    with pytest.raises(CloudResponseError) as err:
        await make(session, []).request("GET", str(server.make_url("/huge")))
    assert "answer too large" in str(err.value) and err.value.status == 200


async def test_large_body_below_the_cap_is_read_completely(server, session):
    response = await make(session, []).request("GET", str(server.make_url("/big")))
    assert len(response.text) == 1_500_000


async def test_body_uses_the_response_charset(server, session):
    response = await make(session, []).request("GET", str(server.make_url("/latin")))
    assert response.text == "Grünbeck"


def test_empty_body_is_none_and_bad_json_raises():
    assert Response(200, {}, "").json() is None
    with pytest.raises(CloudResponseError, match="not JSON"):
        Response(200, {}, "<html>").json()
