"""Fixtures for client tests. They run real aiohttp servers on 127.0.0.1, so sockets are allowed here."""

from aiohttp import ClientSession, CookieJar
from aiohttp.test_utils import TestServer
import pytest

from custom_components.gruenbeck_softliq.client.const import Endpoints
from tests.fake_cloud import FakeState, make_app


@pytest.fixture(autouse=True)
def _allow_local_sockets(socket_enabled):
    """pytest-homeassistant-custom-component blocks sockets; the client tests need localhost."""
    return


@pytest.fixture
def state() -> FakeState:
    return FakeState()


@pytest.fixture
async def cloud(state):
    server = TestServer(make_app(state))
    await server.start_server()
    yield server
    await server.close()


@pytest.fixture
def endpoints(cloud) -> Endpoints:
    base = str(cloud.make_url("/")).rstrip("/")
    return Endpoints(login=base, api=base, signalr=base)


@pytest.fixture
async def session():
    # unsafe=True: the fake runs on an IP address, which the default jar refuses cookies from.
    async with ClientSession(
        cookie_jar=CookieJar(unsafe=True, quote_cookie=False)
    ) as s:
        yield s
