"""Ways to sign a request."""

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    import niquests
    from niquests.structures import CaseInsensitiveDict

UNAUTHORIZED = 401


class SignInError(RuntimeError):
    """Signing in did not work."""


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


@dataclass(frozen=True, slots=True, kw_only=True)
class AzureCli:
    """A Microsoft Entra token for whoever is signed in to the Azure CLI."""

    tenant: str
    scope: str

    def __call__(self) -> str:
        """Return an access token."""
        executable = shutil.which("az")
        if executable is None:
            message = "The Azure CLI (az) is not installed."
            raise SignInError(message)
        answer = subprocess.run(  # noqa: S603 - The arguments come from the plugin, and no shell reads them
            [
                executable,
                *("account", "get-access-token", "--output", "json"),
                *("--tenant", self.tenant, "--scope", self.scope),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if answer.returncode:
            message = f"{answer.stderr.strip()}\nSign in with: az login --tenant {self.tenant}"
            raise SignInError(message)
        return str(json.loads(answer.stdout)["accessToken"])
