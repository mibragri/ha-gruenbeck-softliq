"""Sign-in (B2C with PKCE), refresh, fallback to sign-in, error mapping."""

import base64
import hashlib
import logging
import time

import pytest
from yarl import URL

from custom_components.gruenbeck_softliq.client.auth import (
    Auth,
    TokenSet,
    extract_code,
    parse_settings,
    pkce_pair,
)
from custom_components.gruenbeck_softliq.client.const import PRODUCTION
from custom_components.gruenbeck_softliq.client.errors import (
    AuthError,
    CloudConnectionError,
    CloudResponseError,
    LoginPageChangedError,
)
from custom_components.gruenbeck_softliq.client.transport import Transport
from tests.fake_cloud import TENANT


def make_auth(session, endpoints, state, *, password=None, tokens=None, saved=None):
    return Auth(
        Transport(session, min_gap=0),
        state.username,
        password if password is not None else state.password,
        endpoints=endpoints,
        tokens=tokens,
        on_tokens=saved.append if saved is not None else None,
    )


def test_pkce_pair_is_s256():
    verifier, challenge = pkce_pair()
    assert 43 <= len(verifier) <= 128
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    assert challenge == expected


def test_parse_settings_reads_fields():
    html = 'x\nvar SETTINGS = {"csrf":"c","transId":"t","sanitizerPolicy":sanitize,"hosts":{"tenant":"/t/P","policy":"P"}};\n'
    assert parse_settings(html) == {
        "csrf": "c",
        "trans_id": "t",
        "policy": "P",
        "tenant": "/t/P",
    }


@pytest.mark.parametrize(
    "html",
    ["<html></html>", "var SETTINGS = {broken};\n", 'var SETTINGS = {"csrf":"c"};\n'],
)
def test_parse_settings_changed_page(html):
    with pytest.raises(LoginPageChangedError):
        parse_settings(html)


def test_extract_code_from_location():
    assert extract_code("msalx://auth?state=s&code=abc-1.2_3", "") == "abc-1.2_3"


def test_extract_code_from_body():
    assert (
        extract_code(
            None, '<a href="msalx%3a%2f%2fauth%3fstate%3ds%26code%3dXYZ">here</a>'
        )
        == "XYZ"
    )


def test_extract_code_missing():
    with pytest.raises(LoginPageChangedError):
        extract_code("msalx://auth?state=s", "<html></html>")


def test_tokenset_roundtrip():
    tokens = TokenSet("a", "r", 123.0, TENANT)
    assert TokenSet.from_dict(tokens.as_dict()) == tokens
    assert TokenSet.from_dict({}) is None
    assert TokenSet.from_dict(None) is None


def test_production_sends_credentials_to_login_host_only():
    assert URL(PRODUCTION.login).host == "gruenbeckb2c.b2clogin.com"


async def test_login_returns_token_and_reports_it(session, endpoints, state):
    saved = []
    auth = make_auth(session, endpoints, state, saved=saved)
    assert await auth.access_token() == "access-1"
    assert saved[-1].refresh_token == "refresh-1"
    assert saved[-1].tenant == TENANT


async def test_password_only_reaches_self_asserted(session, endpoints, state):
    await make_auth(session, endpoints, state).access_token()
    assert state.password_seen_on == [f"{TENANT}/SelfAsserted"]


async def test_wrong_password(session, endpoints, state):
    with pytest.raises(AuthError):
        await make_auth(session, endpoints, state, password="wrong").access_token()


async def test_changed_login_page(session, endpoints, state):
    state.login_page_ok = False
    with pytest.raises(LoginPageChangedError):
        await make_auth(session, endpoints, state).access_token()


async def test_valid_token_is_reused(session, endpoints, state):
    tokens = TokenSet("kept", "r", time.time() + 3600, TENANT)
    assert (
        await make_auth(session, endpoints, state, tokens=tokens).access_token()
        == "kept"
    )
    assert state.calls == []


async def test_refresh_near_expiry(session, endpoints, state):
    state.refresh_tokens.add("refresh-old")
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    assert (
        await make_auth(session, endpoints, state, tokens=tokens).access_token()
        == "access-1"
    )
    assert ("POST", f"{TENANT}/SelfAsserted") not in state.calls


async def test_rejected_refresh_falls_back_to_sign_in(session, endpoints, state):
    state.refresh_ok = False
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    assert (
        await make_auth(session, endpoints, state, tokens=tokens).access_token()
        == "access-1"
    )
    assert ("POST", f"{TENANT}/SelfAsserted") in state.calls


async def test_rejected_refresh_and_wrong_password(session, endpoints, state):
    state.refresh_ok = False
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    with pytest.raises(AuthError):
        await make_auth(
            session, endpoints, state, password="wrong", tokens=tokens
        ).access_token()


async def test_invalidate_forces_refresh(session, endpoints, state):
    auth = make_auth(session, endpoints, state)
    await auth.access_token()
    auth.invalidate()
    assert await auth.access_token() == "access-2"


@pytest.mark.parametrize(
    "tenant", ["@evil.example/x", "//evil.example/x", "/t/../a b", "t/P", ""]
)
def test_parse_settings_rejects_foreign_tenant(tenant):
    html = (
        'var SETTINGS = {"csrf":"c","transId":"t","sanitizerPolicy":sanitize,"hosts":{"tenant":"'
        + tenant
        + '","policy":"P"}};\n'
    )
    with pytest.raises(LoginPageChangedError):
        parse_settings(html)


@pytest.mark.parametrize("tenant", ["@evil.example/x", "//evil.example/x"])
def test_from_dict_rejects_foreign_tenant(tenant):
    data = {
        "access_token": "a",
        "refresh_token": "r",
        "expires_on": 1.0,
        "tenant": tenant,
    }
    assert TokenSet.from_dict(data) is None


def test_tokenset_repr_hides_secrets():
    text = repr(TokenSet("SECRET-A", "SECRET-R", 1.0, "/t/P"))
    assert "SECRET-A" not in text
    assert "SECRET-R" not in text


async def test_server_error_on_refresh_does_not_resend_password(
    session, endpoints, state
):
    state.token_error_status = 503
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    with pytest.raises(CloudResponseError):
        await make_auth(session, endpoints, state, tokens=tokens).access_token()
    assert ("POST", f"{TENANT}/SelfAsserted") not in state.calls


async def test_non_json_rejection_on_refresh_is_auth_error(session, endpoints, state):
    state.refresh_ok = False
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    auth = make_auth(session, endpoints, state, tokens=tokens)
    with pytest.raises(AuthError):
        await auth._refresh(tokens)


async def test_logs_hold_no_secrets(session, endpoints, state, caplog):
    caplog.set_level(logging.DEBUG, logger="custom_components.gruenbeck_softliq")
    auth = make_auth(session, endpoints, state)
    await auth.access_token()
    auth.invalidate()
    assert await auth.access_token() == "access-2"
    for secret in (state.password, state.username, "access-1", "refresh-1"):
        assert secret not in caplog.text


SELF_ASSERTED = ("POST", f"{TENANT}/SelfAsserted")


@pytest.mark.parametrize(
    "setting",
    [
        {
            "confirmed_status": 200
        },  # an interstitial page (new terms, password expired) instead of the redirect
        {"self_asserted_status": 429},  # rate limited instead of checking the password
        {"self_asserted_status": 503},
        {
            "token_text": "<html>maintenance</html>"
        },  # the code exchange answers without JSON
        {"token_error_status": 503},
    ],
)
async def test_failure_after_the_password_was_sent_needs_the_user(
    session, endpoints, state, setting
):
    """Any non-network failure from the SelfAsserted step on: no automatic retry with the password (R13)."""
    for name, value in setting.items():
        setattr(state, name, value)
    auth = make_auth(session, endpoints, state)
    with pytest.raises(LoginPageChangedError):
        await auth.access_token()
    assert state.calls.count(SELF_ASSERTED) == 1


async def test_failed_sign_in_is_not_repeated_by_the_next_caller(
    session, endpoints, state
):
    state.confirmed_status = 200
    auth = make_auth(session, endpoints, state)
    with pytest.raises(LoginPageChangedError):
        await auth.access_token()
    state.confirmed_status = 302
    with pytest.raises(LoginPageChangedError):
        await auth.access_token()
    assert state.calls.count(SELF_ASSERTED) == 1


async def test_rejected_password_is_not_sent_again(session, endpoints, state):
    auth = make_auth(session, endpoints, state, password="wrong")
    for _ in range(2):
        with pytest.raises(AuthError):
            await auth.access_token()
    assert state.calls.count(SELF_ASSERTED) == 1


async def test_failed_sign_in_after_rejected_refresh_is_not_repeated(
    session, endpoints, state
):
    state.refresh_ok = False
    state.confirmed_status = 200
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    auth = make_auth(session, endpoints, state, tokens=tokens)
    for _ in range(2):
        with pytest.raises(LoginPageChangedError):
            await auth.access_token()
    assert state.calls.count(SELF_ASSERTED) == 1


async def test_server_error_before_the_password_stays_retryable(
    session, endpoints, state
):
    state.authorize_status = 503
    auth = make_auth(session, endpoints, state)
    with pytest.raises(CloudResponseError) as err:
        await auth.access_token()
    assert not isinstance(err.value, LoginPageChangedError) and err.value.status == 503
    assert SELF_ASSERTED not in state.calls
    state.authorize_status = 200
    assert await auth.access_token() == "access-1"


async def test_network_error_after_the_password_stays_retryable(
    session, endpoints, state, monkeypatch
):
    auth = make_auth(session, endpoints, state)
    real = auth._transport.request

    async def drop_confirmed(method, url, **kwargs):
        if url.endswith("/confirmed"):
            raise CloudConnectionError("GET /confirmed: ClientConnectorError")
        return await real(method, url, **kwargs)

    monkeypatch.setattr(auth._transport, "request", drop_confirmed)
    with pytest.raises(CloudConnectionError):
        await auth.access_token()
    monkeypatch.setattr(auth._transport, "request", real)
    assert await auth.access_token() == "access-1"


@pytest.mark.parametrize(
    "data",
    [
        {"access_token": "a"},  # incomplete
        {
            "access_token": "a",
            "refresh_token": "r",
            "expires_on": "soon",
            "tenant": TENANT,
        },
    ],
)
def test_from_dict_rejects_broken_tokens(data):
    assert TokenSet.from_dict(data) is None


@pytest.mark.parametrize(
    ("text", "message"),
    [("<html>captcha</html>", "not JSON"), ('{"ok": 1}', "no status")],
)
async def test_unreadable_sign_in_answer(session, endpoints, state, text, message):
    state.overrides[f"{TENANT}/SelfAsserted"] = (200, text)
    with pytest.raises(LoginPageChangedError, match=message):
        await make_auth(session, endpoints, state).access_token()


def test_sign_in_urls_stay_on_the_login_host(session, endpoints, state):
    auth = make_auth(session, endpoints, state)
    assert auth._login_url("/t/P/SelfAsserted") == endpoints.login + "/t/P/SelfAsserted"
    with pytest.raises(LoginPageChangedError):
        auth._login_url("@evil.example/x")


async def test_invalidate_without_tokens_changes_nothing(session, endpoints, state):
    auth = make_auth(session, endpoints, state)
    auth.invalidate()
    assert state.calls == []
    assert await auth.access_token() == "access-1"


async def test_refresh_answer_without_token_is_a_rejection(session, endpoints, state):
    state.overrides[f"{TENANT}/oauth2/v2.0/token"] = (200, '{"token_type": "Bearer"}')
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    with pytest.raises(AuthError):
        await make_auth(session, endpoints, state, tokens=tokens)._refresh(tokens)


@pytest.mark.parametrize(
    ("body", "cause"),
    [
        ('{"token_type": "Bearer"}', "without access_token"),
        ('{"access_token": "a"}', "without expiry"),
    ],
)
async def test_token_answer_without_token_or_expiry(
    session, endpoints, state, body, cause
):
    state.overrides[f"{TENANT}/oauth2/v2.0/token"] = (200, body)
    with pytest.raises(LoginPageChangedError) as err:
        await make_auth(session, endpoints, state).access_token()
    assert cause in str(err.value.__cause__)


async def test_expiry_from_expires_in_and_kept_refresh_token(session, endpoints, state):
    """A refresh answer may carry expires_in instead of expires_on and no new refresh token."""
    state.overrides[f"{TENANT}/oauth2/v2.0/token"] = (
        200,
        '{"access_token": "new", "expires_in": 3600}',
    )
    saved = []
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    auth = make_auth(session, endpoints, state, tokens=tokens, saved=saved)
    before = time.time()
    assert await auth.access_token() == "new"
    assert saved[-1].refresh_token == "refresh-old"
    assert before + 3600 <= saved[-1].expires_on <= time.time() + 3600
