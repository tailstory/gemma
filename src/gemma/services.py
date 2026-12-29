"""APIs, and finding the one a request is for."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    import niquests

    from gemma.auth import Auth

PORTS = {"http": 80, "https": 443}


class UnknownServiceError(LookupError):
    """No installed service fits."""


def origin(url: str) -> tuple[str, str | None, int | None]:
    """Return a URL's scheme, host and port."""
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or PORTS.get(parts.scheme)


def linked_page(response: niquests.Response) -> str | None:
    """Return the ``next`` URL of a ``Link`` header."""
    url: str | None = response.links.get("next", {}).get("url")
    return url


def _asking(response: niquests.Response, parameter: str, value: int) -> str:
    """Return the URL of an answer with one query parameter changed."""
    address = urlsplit(str(response.url))
    query = [(name, old) for name, old in parse_qsl(address.query, keep_blank_values=True) if name != parameter]
    return address._replace(query=urlencode([*query, (parameter, value)])).geturl()


def by_offset(
    rows: str = "items", total: str = "total", offset: str = "offset"
) -> Callable[[niquests.Response], str | None]:
    """Page through answers that hold their rows, how many there are in all, and how many came before.

    The arguments are the names of those three. The offset's is the query parameter's too.
    """

    def next_page(response: niquests.Response) -> str | None:
        try:
            page = response.json()
        except ValueError:
            return None
        if not isinstance(page, dict) or not {rows, total, offset} <= page.keys():
            return None
        following = page[offset] + len(page[rows])
        if not page[rows] or following >= page[total]:
            return None
        return _asking(response, offset, following)

    return next_page


def by_page(page: str = "page", pages: str = "pages") -> Callable[[niquests.Response], str | None]:
    """Page through answers that hold the number of their page, counted from 1, and how many pages there are.

    The arguments are the names of those two. The page's is the query parameter's too.
    """

    def next_page(response: niquests.Response) -> str | None:
        try:
            answer = response.json()
        except ValueError:
            return None
        if not isinstance(answer, dict) or not {page, pages} <= answer.keys() or answer[page] >= answer[pages]:
            return None
        return _asking(response, page, answer[page] + 1)

    return next_page


@dataclass(frozen=True, slots=True)
class Service:
    """One API: where it is and how to sign in to it.

    ``next_page`` returns the URL of the page after an answer, or nothing after the last one.
    ``rows`` is the key of a list's rows, or a function that takes them out of an answer, for an API
    that does not answer with the bare list. ``read_only`` refuses whatever is not a GET or a HEAD.
    ``verify`` is for a server on a private network whose certificate cannot be checked. ``http1`` is
    for one that turns newer versions of HTTP away.
    """

    name: str
    base_url: str
    auth: Auth | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    next_page: Callable[[niquests.Response], str | None] = linked_page
    rows: str | Callable[[Any], Iterable[Any]] | None = None
    read_only: bool = False
    verify: bool = True
    http1: bool = False

    def url(self, path: str) -> str:
        """Return the full URL of a path, or of a URL on this service's own host."""
        if "://" not in path:
            return f"{self.base_url.rstrip('/')}/{path.lstrip('/')}"
        if not self.serves(path):
            message = f"{path} is not on {self.name}'s host."
            raise UnknownServiceError(message)
        return path

    def serves(self, url: str) -> bool:
        """Whether a URL is on this service's host."""
        return origin(url) == origin(self.base_url)

    def listed(self, answer: Any) -> Iterable[Any]:  # noqa: ANN401 - Any JSON
        """Return the rows in a list's answer."""
        if self.rows is None or isinstance(self.rows, str):
            found: Iterable[Any] = answer if self.rows is None else answer[self.rows]
            return found
        return self.rows(answer)

    def page_after(self, response: niquests.Response) -> str | None:
        """Return the full URL of the page after an answer."""
        following = self.next_page(response)
        return None if following is None else urljoin(str(response.url), following)


def by_name(services: Mapping[str, Service], name: str) -> Service:
    """Return the service with this name."""
    if name not in services:
        message = f"There is no service named {name!r}. {_installed(services)}"
        raise UnknownServiceError(message)
    return services[name]


def by_url(services: Mapping[str, Service], url: str) -> Service:
    """Return the service on this URL's host."""
    found = [service for service in services.values() if service.serves(url)]
    if not found:
        message = f"No service is on the host of {url}. {_installed(services)}"
        raise UnknownServiceError(message)
    if len(found) > 1:
        message = f"Name the service: {', '.join(service.name for service in found)} are all on that host."
        raise UnknownServiceError(message)
    return found[0]


def _installed(services: Mapping[str, Service]) -> str:
    return f"Installed: {', '.join(sorted(services))}." if services else "No plugin that adds one is installed."
