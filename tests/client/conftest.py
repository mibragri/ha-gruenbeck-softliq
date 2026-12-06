"""Fixtures for client tests. They run real aiohttp servers on 127.0.0.1, so sockets are allowed here."""
import pytest


@pytest.fixture(autouse=True)
def _allow_local_sockets(socket_enabled):
    """pytest-homeassistant-custom-component blocks sockets; the client tests need localhost."""
    yield
