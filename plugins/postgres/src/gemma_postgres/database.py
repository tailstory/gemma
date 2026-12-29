"""Postgres databases, read by whoever is signed in."""

import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, NamedTuple

import psycopg
import wassima

from gemma import log, timed

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator

READING = "-c default_transaction_read_only=on -c statement_timeout=60s -c lock_timeout=5s"
UPKEEP = "-c lock_timeout=15s"


class Rows(NamedTuple):
    """What a statement returned."""

    columns: list[str]
    values: list[tuple[object, ...]]

    def lines(self) -> Iterator[str]:
        """Yield the column names, then each row, as text."""
        yield " | ".join(self.columns)
        for row in self.values:
            yield " | ".join("" if value is None else " ".join(str(value).split()) for value in row)


@dataclass(frozen=True, slots=True, kw_only=True)
class Postgres:
    """One database and how to sign in to it.

    ``password`` is called for each connection, so a token works where the server takes one as a
    password. ``owner`` is the role that owns the tables, when upkeep needs one.
    """

    host: str
    database: str
    user: str | Callable[[], str]
    password: Callable[[], str]
    port: int = 5432
    owner: str | None = None
    sslmode: str = "verify-full"

    def reading(self) -> psycopg.Connection:
        """Open a connection that cannot change anything."""
        connection = self._open(READING)
        connection.read_only = True
        return connection

    def upkeep(self) -> psycopg.Connection:
        """Open a connection as the owner of the tables."""
        return self._open(UPKEEP if self.owner is None else f"{UPKEEP} -c role={self.owner}")

    def _open(self, options: str) -> psycopg.Connection:
        with timed(f"{self.database} connect"), _trusted_roots() as roots:
            return psycopg.connect(
                host=self.host,
                port=self.port,
                dbname=self.database,
                user=self.user if isinstance(self.user, str) else self.user(),
                password=self.password(),
                sslmode=self.sslmode,
                sslrootcert=str(roots),
                connect_timeout=15,
                application_name="gemma",
                options=options,
                autocommit=True,
            )

    def query(self, connection: psycopg.Connection, statement: str, *, what: str | None = None) -> Rows:
        """Run one statement in a transaction of its own, log it, and time it as ``what`` or its own words.

        A prepared statement cannot hold a second one, which could otherwise end the read-only
        transaction and write.
        """
        sent_at, started = datetime.now(UTC), time.perf_counter()
        answer: Rows | None = None
        failure: str | None = None
        try:
            with timed(f"{self.database} {what or ' '.join(statement.split())}"), connection.transaction():
                cursor = connection.execute(statement.encode(), prepare=True)
                names = [column.name for column in cursor.description or []]
                answer = Rows(names, cursor.fetchall() if names else [])
        except Exception as error:
            failure = repr(error)
            raise
        else:
            return answer
        finally:
            log.record(
                log.Exchange(
                    sent_at=sent_at,
                    service="postgres",
                    method="SQL",
                    url=f"postgresql://{self.host}:{self.port}/{self.database}",
                    request_body=statement,
                    status=None,
                    milliseconds=round((time.perf_counter() - started) * 1000),
                    response_body=None if answer is None else "\n".join(answer.lines()),
                    error=failure,
                )
            )


@contextmanager
def _trusted_roots() -> Generator[Path]:
    """Put the certificates this computer trusts in a file, the only form Postgres's library reads."""
    with TemporaryDirectory() as folder:
        roots = Path(folder) / "roots.pem"
        roots.write_text(wassima.generate_ca_bundle(), encoding="ascii")
        yield roots
