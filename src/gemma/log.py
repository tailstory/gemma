"""The request log: one SQLite file of what was sent and what came back.

It holds no headers, so no credential Gemma adds is in it.
"""

import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, NamedTuple

import platformdirs

if TYPE_CHECKING:
    from collections.abc import Sequence

VARIABLE = "GEMMA_LOG"
KEPT = timedelta(days=30)

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY,
    sent_at TEXT NOT NULL,
    source TEXT NOT NULL,
    service TEXT NOT NULL,
    method TEXT NOT NULL,
    url TEXT NOT NULL,
    request_body TEXT,
    status INTEGER,
    milliseconds INTEGER NOT NULL,
    response_body TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS requests_by_sent_at ON requests (sent_at);
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class Exchange:
    """One request and its answer, or the error that came instead."""

    sent_at: datetime
    service: str
    method: str
    url: str
    request_body: str | None
    status: int | None
    milliseconds: int
    response_body: str | None
    error: str | None = None


class Entry(NamedTuple):
    """A logged request, without its bodies."""

    id: int
    sent_at: str
    source: str
    service: str
    method: str
    url: str
    status: int | None
    milliseconds: int
    error: str | None


_command = "gemma"
_lock = Lock()
_cleaned: set[Path] = set()


def path() -> Path:
    """Return where the file is: ``GEMMA_LOG``, or the data folder of the command that is running."""
    named = os.environ.get(VARIABLE)
    return Path(named) if named else platformdirs.user_data_path(_command, appauthor=False) / "log.db"


def keep_for(command: str) -> None:
    """Keep the log in the data folder of the command of this name."""
    global _command  # noqa: PLW0603 - A process runs one command
    _command = command


def _open() -> sqlite3.Connection:
    where = path()
    where.parent.mkdir(parents=True, exist_ok=True)
    # Answers can be private, so nobody else on the computer may read them.
    where.touch(mode=0o600)
    connection = sqlite3.connect(where, autocommit=True)
    connection.executescript(SCHEMA)
    if where not in _cleaned:
        connection.execute("DELETE FROM requests WHERE sent_at < ?", (_text(datetime.now(UTC) - KEPT),))
        _cleaned.add(where)
    return connection


def _text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def record(exchange: Exchange) -> None:
    """Add a request. A log that cannot be written is a warning, since the request itself was sent."""
    try:
        with _lock, closing(_open()) as connection:
            connection.execute(
                "INSERT INTO requests (sent_at, source, service, method, url, request_body, status,"
                " milliseconds, response_body, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _text(exchange.sent_at),
                    Path(sys.argv[0]).name,
                    exchange.service,
                    exchange.method,
                    exchange.url,
                    exchange.request_body,
                    exchange.status,
                    exchange.milliseconds,
                    exchange.response_body,
                    exchange.error,
                ),
            )
    except (sqlite3.Error, OSError) as error:
        sys.stderr.write(f"The request was not logged: {error}\n")


def newest(count: int) -> Sequence[Entry]:
    """Return the newest requests, oldest first."""
    with closing(_open()) as connection:
        found = connection.execute(
            "SELECT id, sent_at, source, service, method, url, status, milliseconds, error"
            " FROM requests ORDER BY id DESC LIMIT ?",
            (count,),
        ).fetchall()
    return [Entry(*row) for row in reversed(found)]


def bodies(number: int) -> tuple[str | None, str | None] | None:
    """Return what a logged request sent and got back, or nothing when there is no such request."""
    with closing(_open()) as connection:
        found: tuple[str | None, str | None] | None = connection.execute(
            "SELECT request_body, response_body FROM requests WHERE id = ?", (number,)
        ).fetchone()
    return found
