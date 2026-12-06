"""Sign-in (B2C with PKCE), refresh, fallback to sign-in, error mapping."""
import base64
import hashlib
import time

import pytest
from yarl import URL

from custom_components.gruenbeck_softliq.client.auth import Auth, TokenSet, extract_code, parse_settings, pkce_pair
from custom_components.gruenbeck_softliq.client.const import PRODUCTION
from custom_components.gruenbeck_softliq.client.errors import AuthError, LoginPageChangedError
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
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert challenge == expected


def test_parse_settings_reads_fields():
    html = 'x\nvar SETTINGS = {"csrf":"c","transId":"t","sanitizerPolicy":sanitize,"hosts":{"tenant":"/t/P","policy":"P"}};\n'
    assert parse_settings(html) == {"csrf": "c", "trans_id": "t", "policy": "P", "tenant": "/t/P"}


@pytest.mark.parametrize("html", ["<html></html>", "var SETTINGS = {broken};\n", 'var SETTINGS = {"csrf":"c"};\n'])
def test_parse_settings_changed_page(html):
    with pytest.raises(LoginPageChangedError):
        parse_settings(html)


def test_extract_code_from_location():
    assert extract_code("msalx://auth?state=s&code=abc-1.2_3", "") == "abc-1.2_3"


def test_extract_code_from_body():
    assert extract_code(None, '<a href="msalx%3a%2f%2fauth%3fstate%3ds%26code%3dXYZ">here</a>') == "XYZ"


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
    assert await make_auth(session, endpoints, state, tokens=tokens).access_token() == "kept"
    assert state.calls == []


async def test_refresh_near_expiry(session, endpoints, state):
    state.refresh_tokens.add("refresh-old")
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    assert await make_auth(session, endpoints, state, tokens=tokens).access_token() == "access-1"
    assert ("POST", f"{TENANT}/SelfAsserted") not in state.calls


async def test_rejected_refresh_falls_back_to_sign_in(session, endpoints, state):
    state.refresh_ok = False
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    assert await make_auth(session, endpoints, state, tokens=tokens).access_token() == "access-1"
    assert ("POST", f"{TENANT}/SelfAsserted") in state.calls


async def test_rejected_refresh_and_wrong_password(session, endpoints, state):
    state.refresh_ok = False
    tokens = TokenSet("old", "refresh-old", time.time() + 100, TENANT)
    with pytest.raises(AuthError):
        await make_auth(session, endpoints, state, password="wrong", tokens=tokens).access_token()


async def test_invalidate_forces_refresh(session, endpoints, state):
    auth = make_auth(session, endpoints, state)
    await auth.access_token()
    auth.invalidate()
    assert await auth.access_token() == "access-2"
