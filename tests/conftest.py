"""A stand-in API on this computer, and a log of its own for each test."""

import json
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest

from gemma import Plugin, plugins

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from gemma import Service


class Answer(NamedTuple):
    """What the stand-in sends back."""

    status: int = 200
    body: object = None
    headers: dict[str, str] = {}  # noqa: RUF012 - Never changed


class Received(NamedTuple):
    """What the stand-in was sent."""

    method: str
    path: str
    headers: dict[str, str]
    body: str


@dataclass
class Api:
    """The stand-in: it hands each request to ``answer`` and remembers it."""

    url: str = ""
    answer: Callable[[Received], Answer] = lambda _: Answer(body={"ok": True})
    received: list[Received] = field(default_factory=list)


@pytest.fixture
def api() -> Iterator[Api]:
    stand_in = Api()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - The name http.server uses
            """Print nothing."""

        def handle_any(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            request = Received(self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body)
            stand_in.received.append(request)
            answer = stand_in.answer(request)
            content = answer.body if isinstance(answer.body, bytes) else json.dumps(answer.body).encode()
            self.send_response(answer.status)
            for name, value in answer.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_any  # noqa: N815 - The names http.server calls

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    stand_in.url = f"http://127.0.0.1:{server.server_port}"
    yield stand_in
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def waits(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[float]:
    """Keep the log in the test's folder, and collect waits instead of waiting."""
    monkeypatch.setenv("GEMMA_LOG", str(tmp_path / "log.db"))
    waited: list[float] = []
    monkeypatch.setattr(time, "sleep", waited.append)
    return waited


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Make one plugin with these services, and whatever else it is given, look installed."""

    def add(*services: Service, **rest: Any) -> None:  # noqa: ANN401 - The other fields of a Plugin
        monkeypatch.setattr(plugins, "installed", lambda: {"test": Plugin(services=services, **rest)})

    return add
