"""Errors raised by the client. Messages never contain credentials or tokens."""


class GruenbeckError(Exception):
    """Base class for all client errors."""


class CloudConnectionError(GruenbeckError):
    """The cloud could not be reached (network error or timeout)."""


class CloudResponseError(GruenbeckError):
    """The cloud answered with an unexpected status or content."""

    def __init__(self, status: int, message: str) -> None:
        """Keep the HTTP status next to the message."""
        super().__init__(message)
        self.status = status


class RateLimitedError(CloudResponseError):
    """The cloud kept answering 429 after one wait."""


class LiveStartError(CloudResponseError):
    """The cloud answered 5xx when asked to start a live session (the known firmware hang)."""


class AuthError(GruenbeckError):
    """The cloud rejected the credentials or the refresh token, or refused access with a fresh token (TokenRejectedError)."""


class TokenRejectedError(AuthError):
    """The API refused a freshly issued token: the sign-in worked, access to the data did not."""


class LoginPageChangedError(GruenbeckError):
    """The sign-in pages no longer have the expected structure."""


class WriteError(GruenbeckError):
    """A parameter change was refused or not confirmed by the device."""


class LiveNoDataError(GruenbeckError):
    """A live session ended without delivering any value."""
