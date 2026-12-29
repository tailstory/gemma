"""The log: one SQLite file of what was sent, what came back, and what each command printed.

It holds no headers, so no credential Gemma adds is in it.
"""

import os
import sqlite3
import sys
import time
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
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    command TEXT NOT NULL,
    exit_code INTEGER,
    milliseconds INTEGER
);
CREATE TABLE IF NOT EXISTS printed (
    id INTEGER PRIMARY KEY,
    run INTEGER NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    stream TEXT NOT NULL,
    line TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS printed_by_run ON printed (run);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY,
    run INTEGER,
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

BEFORE_RUNS = "ALTER TABLE requests ADD COLUMN run INTEGER"
"""What a log from before there were runs needs."""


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


class PastRun(NamedTuple):
    """A command that ran. It has no exit code while it runs, or when it was killed."""

    id: int
    started_at: str
    command: str
    exit_code: int | None
    milliseconds: int | None


class Line(NamedTuple):
    """A line a command printed, to ``stdout`` or ``stderr``."""

    stream: str
    text: str


_command = "gemma"
_run: int | None = None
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


def _open(*, any_thread: bool = False) -> sqlite3.Connection:
    where = path()
    where.parent.mkdir(parents=True, exist_ok=True)
    # Answers can be private, so nobody else on the computer may read them.
    where.touch(mode=0o600)
    connection = sqlite3.connect(where, autocommit=True, check_same_thread=not any_thread)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA)
    if where not in _cleaned:
        if "run" not in {column[1] for column in connection.execute("PRAGMA table_info(requests)")}:
            connection.execute(BEFORE_RUNS)
        oldest = _text(datetime.now(UTC) - KEPT)
        connection.execute("DELETE FROM requests WHERE sent_at < ?", (oldest,))
        connection.execute("DELETE FROM runs WHERE started_at < ?", (oldest,))
        _cleaned.add(where)
    return connection


def _text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


class Run:
    """A command that is running. The requests it sends are logged as its own."""

    def __init__(self, command: str) -> None:
        global _run  # noqa: PLW0603 - A process runs one command
        self._started = time.perf_counter()
        # A command may print from any thread; ``runs`` lets one in at a time.
        self._connection = _open(any_thread=True)
        # A line is not worth waiting for the disk.
        self._connection.execute("PRAGMA synchronous = OFF")
        self.id = _run = self._connection.execute(
            "INSERT INTO runs (started_at, command) VALUES (?, ?)", (_text(datetime.now(UTC)), command)
        ).lastrowid

    def add(self, line: Line) -> None:
        """Keep a line it printed."""
        self._connection.execute("INSERT INTO printed (run, stream, line) VALUES (?, ?, ?)", (self.id, *line))

    def finish(self, exit_code: int) -> None:
        """Keep how it ended."""
        self._connection.execute(
            "UPDATE runs SET exit_code = ?, milliseconds = ? WHERE id = ?",
            (exit_code, round((time.perf_counter() - self._started) * 1000), self.id),
        )

    def close(self) -> None:
        """Stop logging requests as its own."""
        global _run  # noqa: PLW0603 - A process runs one command
        _run = None
        self._connection.close()


def record(exchange: Exchange) -> None:
    """Add a request. A log that cannot be written is a warning, since the request itself was sent."""
    try:
        with _lock, closing(_open()) as connection:
            connection.execute(
                "INSERT INTO requests (run, sent_at, source, service, method, url, request_body, status,"
                " milliseconds, response_body, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _run,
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


def newest(count: int, *, run: int | None = None) -> Sequence[Entry]:
    """Return the newest requests, or the newest a run sent, oldest first."""
    with closing(_open()) as connection:
        found = connection.execute(
            "SELECT id, sent_at, source, service, method, url, status, milliseconds, error"
            " FROM requests WHERE run = ?1 OR ?1 IS NULL ORDER BY id DESC LIMIT ?2",
            (run, count),
        ).fetchall()
    return [Entry(*row) for row in reversed(found)]


def bodies(number: int) -> tuple[str | None, str | None] | None:
    """Return what a logged request sent and got back, or nothing when there is no such request."""
    with closing(_open()) as connection:
        found: tuple[str | None, str | None] | None = connection.execute(
            "SELECT request_body, response_body FROM requests WHERE id = ?", (number,)
        ).fetchone()
    return found


def runs(count: int) -> Sequence[PastRun]:
    """Return the newest runs, oldest first."""
    with closing(_open()) as connection:
        found = connection.execute(
            "SELECT id, started_at, command, exit_code, milliseconds FROM runs ORDER BY id DESC LIMIT ?", (count,)
        ).fetchall()
    return [PastRun(*row) for row in reversed(found)]


def printed(run: int) -> Sequence[Line] | None:
    """Return what a run printed, or nothing when there is no such run."""
    with closing(_open()) as connection:
        if connection.execute("SELECT id FROM runs WHERE id = ?", (run,)).fetchone() is None:
            return None
        found = connection.execute("SELECT stream, line FROM printed WHERE run = ? ORDER BY id", (run,)).fetchall()
    return [Line(*row) for row in found]
