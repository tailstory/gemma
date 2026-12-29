"""Signed-in ``niquests`` sessions."""

import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import niquests
from niquests.adapters import BaseAdapter

from gemma import log, plugins, services
from gemma.auth import SignInError

if TYPE_CHECKING:
    from gemma.services import Service

TIMEOUT = 60
ATTEMPTS = 4
LONGEST_WAIT = 60.0

BAD_REQUEST = 400
TOO_MANY_REQUESTS = 429
SERVER_ERROR = 500
SAFE_TO_REPEAT = frozenset({"DELETE", "GET", "HEAD", "OPTIONS", "PUT"})


class OtherHostError(niquests.RequestException):
    """A request, or a redirect, was for a host that is not the service's."""


def _text(body: object) -> str | None:
    """Return a body as text, or nothing when it is not text."""
    if isinstance(body, str):
        return body
    if not isinstance(body, bytes | bytearray):
        return None
    try:
        return body.decode()
    except UnicodeDecodeError:
        return None


def _wait(response: niquests.Response, attempt: int) -> float:
    """Return how long to wait before trying again: what the server asked for, or longer each time."""
    asked = str(response.headers.get("Retry-After", ""))
    return min(float(asked) if asked.isdecimal() else 2.0**attempt, LONGEST_WAIT)


class Wire(BaseAdapter):
    """Signs, logs and, where it is safe, repeats each request a session puts on the wire.

    A session sends a redirect through here as a request of its own, so each hop is checked too.
    """

    def __init__(self, service: Service, inner: BaseAdapter) -> None:
        super().__init__()
        self.service = service
        self.inner = inner

    def send(self, request: niquests.PreparedRequest, *args: Any, **kwargs: Any) -> niquests.Response:  # noqa: ANN401 - Passed on
        """Send a request to the service's own host."""
        if not self.service.serves(str(request.url)):
            message = f"{request.url} is not on {self.service.name}'s host, so it was not sent."
            raise OtherHostError(message, request=request)
        auth = self.service.auth
        repeatable = request.body is None or isinstance(request.body, str | bytes)
        renewed = False
        attempt = 1
        while True:
            if auth is not None:
                auth.sign(request)
            response = self._logged(request, *args, **kwargs)
            if auth is not None and auth.signed_out(response):
                auth.forget()
                if repeatable and not renewed:
                    renewed = True
                    continue
                if (response.status_code or 0) < BAD_REQUEST:
                    message = f"{self.service.name} still answers as if signed out."
                    raise SignInError(message)
                return response
            if not repeatable or attempt == ATTEMPTS or not self._worth_repeating(request, response):
                return response
            time.sleep(_wait(response, attempt))
            attempt += 1

    @staticmethod
    def _worth_repeating(request: niquests.PreparedRequest, response: niquests.Response) -> bool:
        """Whether the server turned the request away, or failed at one that is safe to repeat."""
        status = response.status_code or 0
        return status == TOO_MANY_REQUESTS or (status >= SERVER_ERROR and request.method in SAFE_TO_REPEAT)

    def _logged(self, request: niquests.PreparedRequest, *args: Any, **kwargs: Any) -> niquests.Response:  # noqa: ANN401 - Passed on
        sent_at, started = datetime.now(UTC), time.perf_counter()
        response: niquests.Response | None = None
        failure: str | None = None
        try:
            response = self.inner.send(request, *args, **kwargs)
            if not kwargs.get("stream"):
                _ = response.content
        except Exception as error:
            failure = repr(error)
            raise
        else:
            return response
        finally:
            log.record(
                log.Exchange(
                    sent_at=sent_at,
                    service=self.service.name,
                    method=str(request.method),
                    url=str(request.url),
                    request_body=_text(request.body),
                    status=None if response is None else response.status_code,
                    milliseconds=round((time.perf_counter() - started) * 1000),
                    response_body=None if response is None or kwargs.get("stream") else _text(response.content),
                    error=failure,
                )
            )

    def close(self) -> None:
        """Close the connections."""
        self.inner.close()


def _raise(response: niquests.PreparedRequest | niquests.Response, /, **_: object) -> None:
    if isinstance(response, niquests.Response) and (response.status_code or 0) >= BAD_REQUEST:
        method = response.request.method if response.request else None
        message = f"{method} {response.url} answered {response.status_code}: {response.text}"
        raise niquests.HTTPError(message, response=response)


def connect(service: Service) -> niquests.Session:
    """Return a session that signs in to a service."""
    connected = niquests.Session(base_url=service.base_url, timeout=TIMEOUT)
    for name, value in service.headers.items():
        connected.headers[name] = value
    for prefix, adapter in list(connected.adapters.items()):
        connected.mount(prefix, Wire(service, adapter))
    return connected


def session(name: str) -> niquests.Session:
    """Return a signed-in session for a script, by the service's name. A failed request raises."""
    connected = connect(services.by_name(plugins.services(), name))
    connected.hooks["response"].append(_raise)
    return connected
