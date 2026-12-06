"""Facade end to end against the fake cloud, and redaction."""
from custom_components.gruenbeck_softliq.client import REDACTED, GruenbeckClient, redact


async def test_facade_end_to_end(session, endpoints, state):
    saved = []
    client = GruenbeckClient(session, state.username, state.password, endpoints=endpoints, min_gap=0, on_tokens=saved.append)
    [device] = await client.devices()
    assert (await client.parameters(device.id))["psetsoft"] == 5
    values = await client.live(device.id, device.serial, 0.5)
    assert values["msaltrange"] == 60
    assert saved, "tokens must be reported for persistence"
    assert client.recent_responses()


def test_redact_keys_and_secrets():
    data = {
        "id": "dev-0001",
        "serialNumber": "SN0000TEST",
        "name": "softliQ SN0000TEST",
        "nested": [{"accessToken": "t", "pmailadress": "a@b", "keep": 1}],
        "path": "/api/devices/dev-0001/",
    }
    out = redact(data, ["SN0000TEST", "dev-0001", ""])
    assert out["id"] == REDACTED and out["serialNumber"] == REDACTED
    assert out["name"] == f"softliQ {REDACTED}"
    assert out["nested"][0] == {"accessToken": REDACTED, "pmailadress": REDACTED, "keep": 1}
    assert out["path"] == f"/api/devices/{REDACTED}/"


def test_redact_recent_style_entry():
    entry = {
        "method": "GET",
        "path": "/api/devices/dev-0001/",
        "status": 200,
        "body": {"accessToken": "tok", "serialNumber": "SN0000TEST", "nested": {"refresh_token": "r"}},
    }
    out = redact(entry, ["SN0000TEST", "dev-0001"])
    text = repr(out)
    assert out["body"]["accessToken"] == REDACTED
    assert out["body"]["nested"]["refresh_token"] == REDACTED
    assert "tok" not in text.replace("token", "").replace("Token", "")
    assert "SN0000TEST" not in text and "dev-0001" not in text
    assert "'r'" not in text
