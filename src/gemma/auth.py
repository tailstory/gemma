"""Ways to sign a request."""

import os
from base64 import b64encode
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from gemma.timing import timed

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    import niquests
    from niquests.structures import CaseInsensitiveDict

UNAUTHORIZED = 401


class SignInError(RuntimeError):
    """Signing in did not work."""


def from_environment(name: str) -> str:
    """Return a secret from an environment variable, or say that it has to be set."""
    value = os.environ.get(name)
    if not value:
        message = f"Set {name} first."
        raise SignInError(message)
    return value


class Auth(Protocol):
    """What Gemma asks of a sign-in. It is kept for the life of the process."""

    def sign(self, request: niquests.PreparedRequest) -> None:
        """Add the credential to a request, getting one first when there is none."""

    def signed_out(self, response: niquests.Response) -> bool:
        """Whether this answer means the credential no longer works."""

    def forget(self) -> None:
        """Drop the credential, so the next request gets a new one."""


def _headers(request: niquests.PreparedRequest) -> CaseInsensitiveDict:
    if request.headers is None:
        message = "The request was not prepared."
        raise ValueError(message)
    return request.headers


@dataclass(slots=True)
class ApiKey:
    """A secret sent in a header."""

    header: str
    secret: Callable[[], str]
    _value: str | None = field(default=None, init=False, repr=False)

    def sign(self, request: niquests.PreparedRequest) -> None:
        """Set the header."""
        if self._value is None:
            with timed("sign in"):
                self._value = self.secret()
        _headers(request)[self.header] = self._value

    def signed_out(self, response: niquests.Response) -> bool:
        """Whether the answer is a 401."""
        return response.status_code == UNAUTHORIZED

    def forget(self) -> None:
        """Drop the secret."""
        self._value = None


class Bearer(ApiKey):
    """A token sent as ``Authorization: Bearer``."""

    __slots__ = ()

    def __init__(self, token: Callable[[], str]) -> None:
        super().__init__("Authorization", lambda: f"Bearer {token()}")


class Basic(ApiKey):
    """A name and a password, sent as ``Authorization: Basic``. ``login`` returns the two."""

    __slots__ = ()

    def __init__(self, login: Callable[[], tuple[str, str]]) -> None:
        super().__init__("Authorization", lambda: f"Basic {b64encode(':'.join(login()).encode()).decode()}")


@dataclass(slots=True)
class CookieLogin:
    """A login that answers with cookies.

    ``expired`` recognizes a signed-out answer, which is often a redirect to a login page. It is
    given each answer as the server sent it, before any redirect is followed.
    """

    log_in: Callable[[], Mapping[str, str]]
    expired: Callable[[niquests.Response], bool]
    _cookies: Mapping[str, str] | None = field(default=None, init=False, repr=False)

    def sign(self, request: niquests.PreparedRequest) -> None:
        """Add the login's cookies to those the request already has."""
        if self._cookies is None:
            with timed("sign in"):
                self._cookies = self.log_in()
        headers = _headers(request)
        present = dict(pair.split("=", 1) for pair in str(headers.get("Cookie", "")).split("; ") if "=" in pair)
        headers["Cookie"] = "; ".join(f"{name}={value}" for name, value in (present | dict(self._cookies)).items())

    def signed_out(self, response: niquests.Response) -> bool:
        """Whether ``expired`` says so."""
        return self.expired(response)

    def forget(self) -> None:
        """Drop the cookies."""
        self._cookies = None
