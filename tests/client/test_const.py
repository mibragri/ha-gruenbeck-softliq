"""Endpoint helpers."""

from custom_components.gruenbeck_softliq.client.const import PRODUCTION, Endpoints


def test_signalr_websocket_url():
    assert (
        PRODUCTION.signalr_ws == "wss://prod-eu-gruenbeck-signalr.service.signalr.net"
    )
    assert (
        Endpoints(signalr="http://127.0.0.1:8099").signalr_ws == "ws://127.0.0.1:8099"
    )
    assert (
        Endpoints(signalr="ws://already.example").signalr_ws == "ws://already.example"
    )
