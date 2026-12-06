"""Fixed values of the Grünbeck cloud protocol."""
from __future__ import annotations

from dataclasses import dataclass

CLIENT_ID = "5a83cc16-ffb1-42e9-9859-9fbf07f36df8"
REDIRECT_URI = f"msal{CLIENT_ID}://auth"
SCOPE = "https://gruenbeckb2c.onmicrosoft.com/iot/user_impersonation openid profile offline_access"
AUTHORIZE_PATH = "/a50d35c1-202f-4da7-aa87-76e51a3098c6/b2c_1a_signinup/oauth2/v2.0/authorize"
API_VERSION = "2024-05-02"
USER_AGENT_APP = "Gruenbeck/354 CFNetwork/1209 Darwin/20.2.0"
USER_AGENT_WS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 14_2 like Mac OS X)"
    " AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)
HUB = "gruenbeck"
RECORD_SEPARATOR = "\x1e"
WS_HANDSHAKE = '{"protocol":"json","version":1}' + RECORD_SEPARATOR
LIVE_TARGETS = frozenset({"SendOneTimeMessageToDevice", "SendMessageToDevice"})
WS_TYPE_INVOCATION = 1
WS_TYPE_CLOSE = 7
TOKEN_REFRESH_MARGIN_S = 600
MIN_REQUEST_GAP_S = 1.0
REQUEST_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class Endpoints:
    """Base URLs. Tests and the podman check point them at the fake cloud."""

    login: str = "https://gruenbeckb2c.b2clogin.com"
    api: str = "https://prod-eu-gruenbeck-api.azurewebsites.net"
    signalr: str = "https://prod-eu-gruenbeck-signalr.service.signalr.net"

    @property
    def signalr_ws(self) -> str:
        """WebSocket form of the SignalR base URL."""
        for http, ws in (("https://", "wss://"), ("http://", "ws://")):
            if self.signalr.startswith(http):
                return ws + self.signalr[len(http):]
        return self.signalr


PRODUCTION = Endpoints()
