"""Sign-in to the Grünbeck cloud (Azure AD B2C, authorization code with PKCE) and token refresh.

The password is sent in exactly one request: the B2C SelfAsserted form on the login host.
Only a network error, or a failure before that request, may lead to an automatic new sign-in.
Any other failure from that request on is a LoginPageChangedError and is kept: the same Auth
raises it again instead of sending the password once more (R13).
"""

import asyncio
import base64
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import logging
import re
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit
import uuid

from .const import (
    AUTHORIZE_PATH,
    CLIENT_ID,
    PRODUCTION,
    REDIRECT_URI,
    SCOPE,
    TOKEN_REFRESH_MARGIN_S,
    USER_AGENT_APP,
    Endpoints,
)
from .errors import AuthError, CloudResponseError, GruenbeckError, LoginPageChangedError
from .transport import Transport

_LOGGER = logging.getLogger(__name__)

SETTINGS_RE = re.compile(r"^var SETTINGS = (.+);", re.MULTILINE)
SANITIZER_RE = re.compile(r'"sanitizerPolicy":(.+),"hosts"')
TENANT_RE = re.compile(r"^/[A-Za-z0-9._\-/]+$")
BODY_CODE_RE = re.compile(r"code%3d([^%\"&<>\s]+)")

HTML_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-de",
    "User-Agent": USER_AGENT_APP,
}
TOKEN_HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "de-de",
    "User-Agent": USER_AGENT_APP,
    "x-client-SKU": "MSAL.iOS",
    "x-client-Ver": "0.8.0",
    "x-client-OS": "14.3",
    "x-client-DM": "iPhone",
}
AUTHORIZE_PARAMS = {
    "x-client-Ver": "0.8.0",
    "client_info": "1",
    "response_type": "code",
    "code_challenge_method": "S256",
    "x-client-OS": "14.3",
    "scope": SCOPE,
    "x-client-SKU": "MSAL.iOS",
    "x-client-CPU": "64",
    "redirect_uri": REDIRECT_URI,
    "client_id": CLIENT_ID,
    "haschrome": "1",
    "return-client-request-id": "true",
    "x-client-DM": "iPhone",
}


def _valid_tenant(tenant: str) -> bool:
    """A tenant is a plain path on the login host: no host, userinfo or empty segments."""
    return bool(TENANT_RE.match(tenant)) and "//" not in tenant


@dataclass(frozen=True)
class TokenSet:
    """Tokens of one sign-in; stored by the integration so a restart needs no new sign-in."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_on: float
    tenant: str

    def needs_refresh(self, now: float) -> bool:
        """Whether the access token expires within the refresh margin."""
        return now >= self.expires_on - TOKEN_REFRESH_MARGIN_S

    def as_dict(self) -> dict[str, Any]:
        """Plain dict for the config entry."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> TokenSet | None:
        """Tokens from the config entry, or None if missing or invalid."""
        if not data:
            return None
        try:
            tokens = cls(
                str(data["access_token"]),
                str(data["refresh_token"]),
                float(data["expires_on"]),
                str(data["tenant"]),
            )
        except KeyError, TypeError, ValueError:
            return None
        return tokens if _valid_tenant(tokens.tenant) else None


def pkce_pair() -> tuple[str, str]:
    """Code verifier and S256 challenge (RFC 7636)."""
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    return verifier, challenge


def parse_settings(html: str) -> dict[str, str]:
    """Read csrf token, transaction id, policy and tenant from the sign-in page."""
    match = SETTINGS_RE.search(html)
    if not match:
        raise LoginPageChangedError("SETTINGS block not found on the sign-in page")
    raw = SANITIZER_RE.sub(r'"sanitizerPolicy":"\1","hosts"', match.group(1))
    try:
        settings = json.loads(raw)
        result = {
            "csrf": str(settings["csrf"]),
            "trans_id": str(settings["transId"]),
            "policy": str(settings["hosts"]["policy"]),
            "tenant": str(settings["hosts"]["tenant"]),
        }
    except (ValueError, KeyError, TypeError) as err:
        raise LoginPageChangedError("sign-in page settings are unreadable") from err
    if not _valid_tenant(result["tenant"]):
        raise LoginPageChangedError("sign-in page names an unexpected tenant")
    return result


def extract_code(location: str | None, body: str) -> str:
    """Authorization code from the redirect target, or from the redirect page body."""
    if location:
        code = parse_qs(urlsplit(location).query).get("code")
        if code:
            return code[0]
    match = BODY_CODE_RE.search(body)
    if match:
        return match.group(1)
    raise LoginPageChangedError("authorization code not found in the redirect")


def _self_asserted_status(text: str) -> str:
    try:
        body = json.loads(text)
    except ValueError as err:
        raise LoginPageChangedError("sign-in answer is not JSON") from err
    if not isinstance(body, dict) or "status" not in body:
        raise LoginPageChangedError("sign-in answer has no status")
    return str(body["status"])


class Auth:
    """Holds the tokens of one account and renews them when needed."""

    def __init__(
        self,
        transport: Transport,
        username: str,
        password: str,
        *,
        endpoints: Endpoints = PRODUCTION,
        tokens: TokenSet | None = None,
        on_tokens: Callable[[TokenSet], None] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold the credentials and, if stored, the tokens of one account."""
        self._transport = transport
        self._username = username
        self._password = password
        self._endpoints = endpoints
        self._tokens = tokens
        self._on_tokens = on_tokens
        self._clock = clock
        self._lock = asyncio.Lock()
        self._login_failure: GruenbeckError | None = None

    def _login_url(self, path: str) -> str:
        """Login-host URL for path; refuses anything that would leave the login host."""
        url = self._endpoints.login + path
        if (
            urlsplit(url).hostname != urlsplit(self._endpoints.login).hostname
            or "@" in urlsplit(url).netloc
        ):
            raise LoginPageChangedError("sign-in URL leaves the login host")
        return url

    def invalidate(self) -> None:
        """Force a refresh before the next request (after the API answered 401)."""
        if self._tokens is not None:
            self._tokens = replace(self._tokens, expires_on=0.0)

    async def access_token(self) -> str:
        """A valid access token; refreshes or signs in when needed."""
        async with self._lock:
            tokens = self._tokens
            if tokens is None:
                tokens = await self._login()
            elif tokens.needs_refresh(self._clock()):
                try:
                    tokens = await self._refresh(tokens)
                except AuthError:
                    _LOGGER.info("Token refresh was rejected, signing in again")
                    tokens = await self._login()
            return tokens.access_token

    async def _login(self) -> TokenSet:
        """Sign in; a rejected or failed sign-in is remembered and raised again without contacting the cloud."""
        if self._login_failure is not None:
            raise type(self._login_failure)(str(self._login_failure))
        try:
            return await self._sign_in()
        except (AuthError, LoginPageChangedError) as err:
            self._login_failure = err
            raise

    async def _sign_in(self) -> TokenSet:
        login = self._endpoints.login
        self._transport.session.cookie_jar.clear()
        verifier, challenge = pkce_pair()
        params = {
            **AUTHORIZE_PARAMS,
            "state": secrets.token_urlsafe(24),
            "client-request-id": str(uuid.uuid4()),
            "code_challenge": challenge,
        }
        page = await self._transport.request(
            "GET", login + AUTHORIZE_PATH, params=params, headers=HTML_HEADERS
        )
        settings = parse_settings(page.text)
        try:
            return await self._send_password(settings, verifier)
        except CloudResponseError as err:
            # The password has been sent: an automatic retry would send it again. Network errors pass.
            raise LoginPageChangedError(
                f"sign-in step answered unexpectedly (HTTP {err.status})"
            ) from err

    async def _send_password(self, settings: dict[str, str], verifier: str) -> TokenSet:
        login = self._endpoints.login
        tenant = settings["tenant"]
        flow = {"tx": settings["trans_id"], "p": settings["policy"]}
        answer = await self._transport.request(
            "POST",
            self._login_url(f"{tenant}/SelfAsserted"),
            params=flow,
            data={
                "request_type": "RESPONSE",
                "signInName": self._username,
                "password": self._password,
            },
            headers={
                **HTML_HEADERS,
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-CSRF-TOKEN": settings["csrf"],
                "X-Requested-With": "XMLHttpRequest",
                "Origin": login,
            },
            ok=(200, 400),
            retry_429=False,
        )
        if _self_asserted_status(answer.text) != "200":
            raise AuthError("Grünbeck rejected the email address or password")
        redirect = await self._transport.request(
            "GET",
            self._login_url(f"{tenant}/api/CombinedSigninAndSignup/confirmed"),
            params={"csrf_token": settings["csrf"], **flow},
            headers=HTML_HEADERS,
            ok=(302,),
        )
        code = extract_code(redirect.headers.get("Location"), redirect.text)
        response = await self._transport.request(
            "POST",
            self._login_url(f"{tenant}/oauth2/v2.0/token"),
            data={
                "client_info": "1",
                "scope": SCOPE,
                "code": code,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
                "redirect_uri": REDIRECT_URI,
                "client_id": CLIENT_ID,
            },
            headers=TOKEN_HEADERS,
        )
        return self._store(response.json(), tenant)

    async def _refresh(self, tokens: TokenSet) -> TokenSet:
        response = await self._transport.request(
            "POST",
            self._login_url(f"{tokens.tenant}/oauth2/v2.0/token"),
            data={
                "client_info": "1",
                "scope": SCOPE,
                "grant_type": "refresh_token",
                "refresh_token": tokens.refresh_token,
                "client_id": CLIENT_ID,
            },
            headers=TOKEN_HEADERS,
            ok=(200, 400, 401),
        )
        if response.status != 200:
            raise AuthError("Grünbeck rejected the refresh token")
        body = response.json()
        if not isinstance(body, dict) or "access_token" not in body:
            raise AuthError("Grünbeck rejected the refresh token")
        return self._store(body, tokens.tenant)

    def _store(self, body: Any, tenant: str) -> TokenSet:
        if not isinstance(body, dict) or "access_token" not in body:
            raise CloudResponseError(200, "token answer without access_token")
        try:
            if "expires_on" in body:
                expires_on = float(body["expires_on"])
            else:
                expires_on = self._clock() + float(body["expires_in"])
        except (KeyError, TypeError, ValueError) as err:
            raise CloudResponseError(200, "token answer without expiry") from err
        refresh = body.get("refresh_token") or (
            self._tokens.refresh_token if self._tokens else ""
        )
        tokens = TokenSet(str(body["access_token"]), str(refresh), expires_on, tenant)
        self._tokens = tokens
        if self._on_tokens is not None:
            self._on_tokens(tokens)
        return tokens
