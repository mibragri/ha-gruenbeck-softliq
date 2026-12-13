"""Facade end to end against the fake cloud, and redaction."""

from custom_components.gruenbeck_softliq.client import REDACTED, GruenbeckClient, redact


async def test_facade_end_to_end(session, endpoints, state):
    saved = []
    client = GruenbeckClient(
        session,
        state.username,
        state.password,
        endpoints=endpoints,
        min_gap=0,
        on_tokens=saved.append,
    )
    [device] = await client.devices()
    assert (await client.device(device.id)).serial == "SN0000TEST"
    assert (await client.parameters(device.id))["psetsoft"] == 5
    assert (await client.salt_history(device.id))[-1].value == 125.0
    assert (await client.water_history(device.id))[-1].value == 140.0
    assert (await client.set_parameters(device.id, {"pmode": 1}))["pmode"] == 1
    await client.regenerate(device.id)
    assert ("POST", f"/api/devices/{device.id}/regenerate") in state.calls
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
    assert out["name"] == REDACTED
    assert "SN0000TEST" not in repr(out)
    assert out["nested"][0] == {
        "accessToken": REDACTED,
        "pmailadress": REDACTED,
        "keep": 1,
    }
    assert out["path"] == f"/api/devices/{REDACTED}/"


def test_redact_recent_style_entry():
    entry = {
        "method": "GET",
        "path": "/api/devices/dev-0001/",
        "status": 200,
        "body": {
            "accessToken": "tok",
            "serialNumber": "SN0000TEST",
            "nested": {"refresh_token": "r"},
        },
    }
    out = redact(entry, ["SN0000TEST", "dev-0001"])
    text = repr(out)
    assert out["body"]["accessToken"] == REDACTED
    assert out["body"]["nested"]["refresh_token"] == REDACTED
    for leaked in ("'tok'", "'r'", "SN0000TEST", "dev-0001"):
        assert leaked not in text


def test_redact_key_spellings_and_secret_keys():
    out = redact(
        {
            "refreshToken": "a",
            "SerialNumber": "b",
            "id_token": "c",
            "Email": "d",
            "keep": 1,
        }
    )
    assert out == {
        "refreshToken": REDACTED,
        "SerialNumber": REDACTED,
        "id_token": REDACTED,
        "Email": REDACTED,
        "keep": 1,
    }
    assert redact({"dev-0001": 1}, ["dev-0001"]) == {REDACTED: 1}
    assert redact("abcd", ["ab", "abcd"]) == REDACTED


async def test_recent_responses_redacted_after_facade_run(session, endpoints, state):
    client = GruenbeckClient(
        session, state.username, state.password, endpoints=endpoints, min_gap=0
    )
    [device] = await client.devices()
    await client.parameters(device.id)
    await client.live(device.id, device.serial, 0.5)
    entries = client.recent_responses()
    assert entries
    text = repr(redact(entries, [device.serial, device.id]))
    for leaked in ("SN0000TEST", "dev-0001", "ws-token-fake", "access-1", "refresh-1"):
        assert leaked not in text


async def test_live_sessions_do_not_push_rest_answers_out(session, endpoints, state):
    client = GruenbeckClient(
        session, state.username, state.password, endpoints=endpoints, min_gap=0
    )
    [device] = await client.devices()
    await client.parameters(device.id)
    for _ in range(6):  # 4 recorded calls each: more than the ring holds
        await client.live(device.id, device.serial, 0.1)
    entries = client.recent_responses()
    by_path = {entry["path"]: entry for entry in entries}
    assert by_path["/api/devices/dev-0001/parameters"]["body"] == state.parameters
    live = [entry for entry in entries if "realtime" in entry["path"]]
    assert live and all(entry["body"] is None for entry in live)
