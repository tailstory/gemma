"""Signed-in ``niquests`` sessions."""

import json
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import niquests
from niquests.adapters import BaseAdapter

from gemma import log, plugins, services
from gemma.auth import SignInError
from gemma.services import Service
from gemma.timing import timed

if TYPE_CHECKING:
    from collections.abc import Iterator

TIMEOUT = 60
ATTEMPTS = 4
LONGEST_WAIT = 60.0

BAD_REQUEST = 400
TOO_MANY_REQUESTS = 429
SERVER_ERROR = 500
READS = frozenset({"GET", "HEAD"})
SAFE_TO_REPEAT = frozenset({"DELETE", "GET", "HEAD", "OPTIONS", "PUT"})


class OtherHostError(niquests.RequestException):
    """A request, or a redirect, was for a host that is not the service's."""


class ReadOnlyError(niquests.RequestException):
    """A request would have changed something on a service that is only read."""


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


def as_query(values: dict[str, Any]) -> dict[str, str | list[str] | None]:
    """Return values as a query string spells them: text as it is, anything else as JSON."""
    return {name: value if isinstance(value, str) else json.dumps(value) for name, value in values.items()}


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
        if self.service.read_only and request.method not in READS:
            message = f"{self.service.name} is only read, so {request.method} {request.url} was not sent."
            raise ReadOnlyError(message, request=request)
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
            with timed(f"wait to try {self.service.name} again"):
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
            with timed(f"{self.service.name} {request.method} {request.path_url}") as step:
                response = self.inner.send(request, *args, **kwargs)
                step.outcome = str(response.status_code)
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


class Session(niquests.Session):
    """A session that signs in to one service."""

    def __init__(self, service: Service) -> None:
        super().__init__(
            base_url=service.base_url, timeout=TIMEOUT, disable_http2=service.http1, disable_http3=service.http1
        )
        self.service = service
        self.verify = service.verify
        for name, value in service.headers.items():
            self.headers[name] = value
        for prefix, adapter in list(self.adapters.items()):
            self.mount(prefix, Wire(service, adapter))

    def pages(self, first: niquests.Response, headers: dict[str, str] | None = None) -> Iterator[niquests.Response]:
        """Yield an answer and every page after it, each asked for when it is needed."""
        response = first
        yield response
        while response.ok and (following := self.service.page_after(response)):
            response = self.get(following, headers=headers)
            yield response

    def items(self, path: str, **query: object) -> Iterator[Any]:
        """Yield every row of a list, page by page: ``things.items("/orders", status="open")``."""
        for response in self.pages(self.get(path, params=as_query(query))):
            yield from self.service.listed(response.json())

    def change(self, path: str, body: object) -> niquests.Response:
        """PATCH a record as it is now, so a server that checks ``If-Match`` refuses when it changes in between."""
        return self.patch(path, json=body, headers=self._as_it_is(path))

    def remove(self, path: str) -> niquests.Response:
        """DELETE a record as it is now, so a server that checks ``If-Match`` refuses when it changes in between."""
        return self.delete(path, headers=self._as_it_is(path))

    def _as_it_is(self, path: str) -> dict[str, str]:
        """Return the condition that a record is still the one read now, when the server names its version."""
        version = self.get(path).raise_for_status().headers.get("ETag")
        return {} if version is None else {"If-Match": str(version)}


def session(service: str | Service) -> Session:
    """Return a signed-in session for a script. A failed request raises.

    The service is an installed plugin's, by its name, or one the script describes itself.
    """
    connected = Session(service if isinstance(service, Service) else services.by_name(plugins.services(), service))
    connected.hooks["response"].append(_raise)
    return connected
