"""HA-side fixtures: a fake client instead of the cloud, a config entry, setup and teardown."""

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gruenbeck_softliq.client import SoftenerDevice
from custom_components.gruenbeck_softliq.client.models import parse_history
from custom_components.gruenbeck_softliq.const import CONF_DEVICE_ID, DOMAIN
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME

FIXTURES = Path(__file__).parent.parent / "fixtures"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    return


class FakeClient:
    """Same methods as GruenbeckClient; records calls; errors can be injected."""

    def __init__(self) -> None:
        self.device_data = SoftenerDevice.from_json(load("device.json"))
        self.params: dict[str, Any] = load("parameters.json")
        self.realtime: dict[str, Any] = load("realtime.json")
        self.salt = parse_history(load("salt.json"))
        self.water = parse_history(load("water.json"))
        self.error: Exception | None = None
        self.live_error: Exception | None = None
        self.write_error: Exception | None = None
        self.history_error: Exception | None = None
        self.regenerate_error: Exception | None = None
        self.live_gate: asyncio.Event | None = None
        self.live_cancel_error: Exception | None = (
            None  # raised instead of the cancellation, like a detached session
        )
        self.calls: list[str] = []
        self.written: list[dict[str, Any]] = []
        self.extra_recent: list[dict[str, Any]] = []
        self.detached = (
            False  # like the entry's HTTP session after HA detached it on unload
        )

    def detach(self) -> None:
        self.detached = True

    def _record(self, name: str) -> None:
        self.calls.append(name)
        if self.error is not None:
            raise self.error

    async def devices(self):
        self._record("devices")
        return [self.device_data]

    async def device(self, device_id):
        self._record("device")
        return self.device_data

    async def parameters(self, device_id):
        self._record("parameters")
        return dict(self.params)

    async def salt_history(self, device_id):
        self._record("salt_history")
        if self.history_error is not None:
            raise self.history_error
        return list(self.salt)

    async def water_history(self, device_id):
        self._record("water_history")
        return list(self.water)

    async def set_parameters(self, device_id, changes):
        self.calls.append("set_parameters")
        if self.write_error is not None:
            raise self.write_error
        self.params.update(changes)
        self.written.append(changes)
        return dict(self.params)

    async def regenerate(self, device_id):
        self.calls.append("regenerate")
        if self.regenerate_error is not None:
            raise self.regenerate_error

    async def live(self, device_id, serial, duration):
        self.calls.append("live")
        if self.live_gate is not None:
            try:
                await self.live_gate.wait()
            except asyncio.CancelledError:
                # The real session sends realtime/leave here, but only while the HTTP session is attached.
                self.calls.append("leave_skipped" if self.detached else "leave")
                if self.live_cancel_error is not None:
                    raise self.live_cancel_error from None
                raise
        if self.live_error is not None:
            raise self.live_error
        return dict(self.realtime)

    def recent_responses(self):
        return [
            {
                "method": "GET",
                "path": f"/api/devices/{self.device_data.id}/",
                "status": 200,
                "body": load("device.json"),
            },
            *self.extra_recent,
        ]


@pytest.fixture
def client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="dev-0001",
        title="softliQ.D Test",
        data={
            CONF_USERNAME: "owner@example.invalid",
            CONF_PASSWORD: "correct-password",
            CONF_DEVICE_ID: "dev-0001",
        },
    )


def fake_create_client(client: FakeClient):
    """Stand-in for _create_client: like the real session, the client is detached by an unload callback."""

    def create(hass, entry):
        entry.async_on_unload(client.detach)
        return client

    return create


@pytest.fixture
async def setup_integration(hass, entry, client):
    entry.add_to_hass(hass)
    with patch(
        "custom_components.gruenbeck_softliq._create_client",
        side_effect=fake_create_client(client),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    yield entry
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
