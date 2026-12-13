"""REST calls against the fake cloud."""

import json

import pytest

from custom_components.gruenbeck_softliq.client.api import Answer, Api, same_value
from custom_components.gruenbeck_softliq.client.auth import Auth
from custom_components.gruenbeck_softliq.client.errors import (
    AuthError,
    CloudResponseError,
    LiveStartError,
    TokenRejectedError,
    WriteError,
)
from custom_components.gruenbeck_softliq.client.transport import Transport
from tests.fake_cloud import TENANT


@pytest.fixture
def sleeps():
    return []


@pytest.fixture
def api(session, endpoints, state, sleeps):
    async def fake_sleep(seconds):
        sleeps.append(seconds)

    transport = Transport(session, min_gap=0, sleep=fake_sleep)
    return Api(
        transport,
        Auth(transport, state.username, state.password, endpoints=endpoints),
        endpoints,
    )


async def test_devices(api):
    devices = await api.devices()
    assert [d.id for d in devices] == ["dev-0001"]


async def test_device_and_parameters(api):
    assert (await api.device("dev-0001")).serial == "SN0000TEST"
    assert (await api.parameters("dev-0001"))["pmode"] == 2


async def test_unknown_device(api):
    with pytest.raises(CloudResponseError) as err:
        await api.device("other")
    assert err.value.status == 404


async def test_history(api):
    assert (await api.water_history("dev-0001"))[-1].value == 140.0
    assert (await api.salt_history("dev-0001"))[-1].value == 125.0


async def test_set_parameters_confirmed(api, state):
    result = await api.set_parameters("dev-0001", {"pmode": 1})
    assert result["pmode"] == 1 and state.parameters["pmode"] == 1


async def test_set_parameters_not_confirmed(api, state):
    state.patch_mismatch = True
    with pytest.raises(WriteError, match="pmode"):
        await api.set_parameters("dev-0001", {"pmode": 1})


async def test_set_parameters_refused(api, state):
    state.patch_error = True
    with pytest.raises(WriteError, match="InvalidParameterValue"):
        await api.set_parameters("dev-0001", {"pmode": 9})


async def test_401_refreshes_once(api, state):
    await api.devices()
    state.access_tokens.clear()
    await api.devices()
    assert ("POST", f"{TENANT}/oauth2/v2.0/token") in state.calls


async def test_rate_limit_waits_and_retries(api, state, sleeps):
    await api.devices()
    state.rate_limit_next = 1
    assert len(await api.devices()) == 1
    assert 1.0 in sleeps


async def test_recent_responses_and_password(api, state):
    await api.devices()
    await api.regenerate("dev-0001")
    assert api.recent[-1]["path"] == "/api/devices/dev-0001/regenerate"
    assert ("POST", "/api/devices/dev-0001/regenerate") in state.calls
    assert state.password_seen_on == [f"{TENANT}/SelfAsserted"]


async def test_negotiate(api):
    assert await api.negotiate() == "ws-token-fake"


async def test_persistent_401_raises_token_rejected_after_one_refresh(api, state):
    await api.devices()  # Sign in before counting the refresh.
    state.calls.clear()
    tokens_before = state.token_counter
    path = "/api/devices/dev-0001/"
    state.overrides[path] = (401, '{"error":"unauthorized"}')

    with pytest.raises(TokenRejectedError) as err:
        await api.device("dev-0001")
    assert isinstance(err.value, AuthError)
    assert "dev-0001" not in str(err.value)
    assert (
        str(err.value) == "GET /api/devices/<device>/ unauthorized after token refresh"
    )
    assert state.token_counter == tokens_before + 1
    assert state.calls == [
        ("GET", path),
        ("POST", f"{TENANT}/oauth2/v2.0/token"),
        ("GET", path),
    ]
    assert [r["body"] for r in api.recent if r["status"] == 401] == [
        {"error": "unauthorized"},
        {"error": "unauthorized"},
    ]


async def test_persistent_401_records_both_live_answers_without_bodies(api, state):
    state.overrides["/api/realtime/negotiate"] = (401, "unauthorized")
    with pytest.raises(TokenRejectedError):
        await api.negotiate()
    assert [(r["status"], r["body"]) for r in api.recent_live] == [
        (401, None),
        (401, None),
    ]


SLASH_ID = "softliQ.D/SN0000SLASH"


async def test_device_id_with_slash_is_not_quoted(api, state):
    state.device["id"] = SLASH_ID
    assert (await api.device(SLASH_ID)).id == SLASH_ID
    assert ("GET", f"/api/devices/{SLASH_ID}/") in state.calls


async def test_error_for_device_id_with_slash_hides_the_whole_id(api, state):
    state.device["id"] = SLASH_ID
    state.device_unavailable = True
    with pytest.raises(CloudResponseError) as err:
        await api.parameters(SLASH_ID)
    assert err.value.status == 503
    assert "SN0000SLASH" not in str(err.value) and "softliQ.D" not in str(err.value)
    assert "/api/devices/<device>/parameters" in str(err.value)


@pytest.mark.parametrize(
    ("sent", "echo"),
    [
        ({"pregmo1": "02:00"}, {"pregmo1": "2:00"}),
        ({"prawhard": 22}, {"prawhard": 22.0}),
    ],
)
async def test_set_parameters_accepts_equivalent_echo(api, state, sent, echo):
    state.patch_echo = echo
    assert await api.set_parameters("dev-0001", sent)


@pytest.mark.parametrize(
    ("sent", "echo"),
    [
        ({"pallowpushnotification": False}, {"pallowpushnotification": 0}),
        ({"prawhard": 1}, {"prawhard": True}),
        ({"pregmo1": "02:00"}, {"pregmo1": "02:30"}),
        ({"pregmo1": "--:--"}, {"pregmo1": "00:00"}),
    ],
)
async def test_set_parameters_rejects_different_echo(api, state, sent, echo):
    state.patch_echo = echo
    with pytest.raises(WriteError):
        await api.set_parameters("dev-0001", sent)


@pytest.mark.parametrize(
    ("call", "path", "body", "message"),
    [
        (
            lambda api: api.devices(),
            "/api/devices",
            '{"items": []}',
            "device list is not a list",
        ),
        (
            lambda api: api.parameters("dev-0001"),
            "/api/devices/dev-0001/parameters",
            "[]",
            "parameters are not an object",
        ),
        (
            lambda api: api.device("dev-0001"),
            "/api/devices/dev-0001/",
            '{"id": "dev-0002", "serialNumber": "SN2"}',
            "different device",
        ),
        (
            lambda api: api.negotiate(),
            "/api/realtime/negotiate",
            '{"url": "x"}',
            "without accessToken",
        ),
    ],
)
async def test_unexpected_answer_shapes(api, state, call, path, body, message):
    state.overrides[path] = (200, body)
    with pytest.raises(CloudResponseError, match=message):
        await call(api)


async def test_devices_lists_softeners_only(api, state):
    other = {"id": "dev-9", "serialNumber": "SN9", "series": "GENO-mat"}
    state.overrides["/api/devices"] = (200, json.dumps([state.device, other, "junk"]))
    assert [d.id for d in await api.devices()] == ["dev-0001"]


async def test_realtime_enter_client_error_is_not_a_start_error(api, state):
    state.overrides["/api/devices/dev-0001/realtime/enter"] = (404, "")
    with pytest.raises(CloudResponseError) as err:
        await api.realtime_enter("dev-0001")
    assert err.value.status == 404 and not isinstance(err.value, LiveStartError)


async def test_realtime_refresh_values_and_non_object(api, state):
    path = "/api/devices/dev-0001/realtime/refresh"
    state.overrides[path] = (200, '{"id": "SN0000TEST", "mflow1": 0.2}')
    assert await api.realtime_refresh("dev-0001") == {"id": "SN0000TEST", "mflow1": 0.2}
    state.overrides[path] = (200, "[1]")
    assert await api.realtime_refresh("dev-0001") == {}


def test_recorded_body_that_is_not_json_is_cut():
    assert Answer.parse(200, "").json is None
    assert Answer.parse(200, '{"a": 1}').json == {"a": 1}
    assert Answer.parse(200, "x" * 600).body == "x" * 500


@pytest.mark.parametrize(
    ("call", "path"),
    [
        (lambda api: api.devices(), "/api/devices"),
        (lambda api: api.device("dev-0001"), "/api/devices/dev-0001/"),
        (lambda api: api.parameters("dev-0001"), "/api/devices/dev-0001/parameters"),
        (
            lambda api: api.water_history("dev-0001"),
            "/api/devices/dev-0001/measurements/water",
        ),
        (lambda api: api.negotiate(), "/api/realtime/negotiate"),
    ],
)
async def test_non_json_answer_is_reported_as_such(api, state, call, path):
    state.overrides[path] = (200, "<html>maintenance</html>")
    with pytest.raises(CloudResponseError, match="not JSON"):
        await call(api)


def test_same_value_for_plain_strings():
    assert same_value("eco", "eco")
    assert not same_value("eco", "power")
    assert not same_value("02:00", "--:--")
    assert not same_value("1", 1)
    assert same_value(None, None)
