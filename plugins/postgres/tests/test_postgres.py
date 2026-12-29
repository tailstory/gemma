"""Databases, against a real Postgres server."""

import os
from typing import TYPE_CHECKING

import psycopg
import pytest
from typer.testing import CliRunner, Result

from gemma import log
from gemma_postgres import Postgres, cli

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

SERVER = os.environ.get("GEMMA_TEST_POSTGRES", "")

pytestmark = pytest.mark.skipif(not SERVER, reason="GEMMA_TEST_POSTGRES names no server")


@pytest.fixture
def things() -> Iterator[Postgres]:
    host, _, port = SERVER.partition(":")
    database = Postgres(
        host=host,
        port=int(port),
        database="postgres",
        user=lambda: "postgres",
        password=lambda: "gemma",
        sslmode="disable",
    )
    with database.upkeep() as connection:
        connection.execute("DROP SCHEMA IF EXISTS shop CASCADE")
        connection.execute("CREATE SCHEMA shop")
        connection.execute("CREATE TABLE shop.people (id int PRIMARY KEY)")
        connection.execute("CREATE TABLE shop.orders (id int PRIMARY KEY, person int REFERENCES shop.people, day date)")
        connection.execute("CREATE INDEX by_day ON shop.orders (day)")
        connection.execute("CREATE INDEX by_day_and_person ON shop.orders (day, person)")
        connection.execute("INSERT INTO shop.people VALUES (1)")
        connection.execute("INSERT INTO shop.orders SELECT n, 1, 'today' FROM generate_series(1, 2000) n")
        connection.execute("ANALYZE shop.orders")
        yield database
        connection.execute("DROP SCHEMA shop CASCADE")
        connection.execute("DROP ROLE IF EXISTS nobody_much")


@pytest.fixture
def gemma(things: Postgres, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Result]:
    monkeypatch.setattr("gemma.plugins.load", lambda *_: {"things": things})
    return lambda *arguments: CliRunner().invoke(cli.app, arguments)


def test_a_query(gemma: Callable[..., Result]) -> None:
    result = gemma("query", "things", "SELECT count(*) AS orders, NULL AS nothing FROM shop.orders")

    assert result.stdout == "orders | nothing\n2000 | \n"


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM shop.orders",
        "COMMIT; DELETE FROM shop.orders",
        "SET TRANSACTION READ WRITE; DELETE FROM shop.orders",
    ],
)
def test_a_query_cannot_write(gemma: Callable[..., Result], statement: str) -> None:
    assert gemma("query", "things", statement).exit_code == 1
    assert gemma("query", "things", "SELECT count(*) FROM shop.orders").stdout.split() == ["count", "2000"]


def test_a_query_is_logged(gemma: Callable[..., Result]) -> None:
    gemma("query", "things", "SELECT 1 AS one")
    gemma("query", "things", "SELECT nothing")

    worked, failed = log.newest(2)
    assert log.bodies(worked.id) == ("SELECT 1 AS one", "one\n1")
    assert "nothing" in str(failed.error)
    assert b"password" not in log.path().read_bytes()


def section(report: str, title: str) -> str:
    return report.split(f"== {title}", 1)[1].split("\n\n", 1)[0]


def test_the_check_finds_what_is_wrong(gemma: Callable[..., Result]) -> None:
    result = gemma("check", "things")

    assert result.exit_code == 0, result.stderr
    assert "orders_person_fkey" in section(result.stdout, "Foreign keys")
    covered = section(result.stdout, "Indexes that are the start")
    assert "shop.by_day | shop.by_day_and_person" in covered
    # Only the extension that counts statements may be missing.
    refused = [line for line in result.stdout.splitlines() if line.startswith("Not available")]
    assert all("pg_stat_statements" in line for line in refused)


def test_the_slowest_statements_leave_out_copies_and_upkeep(things: Postgres, gemma: Callable[..., Result]) -> None:
    with things.upkeep() as connection:
        try:
            connection.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
            connection.execute("SELECT pg_stat_statements_reset()")
        except psycopg.Error as error:
            pytest.skip(str(error))
        connection.execute("SELECT count(*) FROM shop.orders")
        connection.execute("CREATE INDEX by_person ON shop.orders (person)")
        connection.execute("ANALYZE shop.orders")

    slowest = section(gemma("check", "things").stdout, "Statements that took the most time")

    assert "SELECT count(*) FROM shop.orders" in slowest
    assert "CREATE INDEX" not in slowest
    assert "ANALYZE" not in slowest


def test_a_vacuum_is_only_a_list_until_it_is_applied(gemma: Callable[..., Result]) -> None:
    vacuumed = "SELECT last_vacuum IS NOT NULL AS done FROM pg_stat_user_tables WHERE relname = 'orders'"

    assert "shop.orders" in gemma("vacuum", "things").stdout
    assert gemma("query", "things", vacuumed).stdout.split() == ["done", "False"]
    assert gemma("vacuum", "things", "--apply").exit_code == 0
    assert gemma("query", "things", vacuumed).stdout.split() == ["done", "True"]


def test_a_table_that_was_not_vacuumed_is_named(things: Postgres, monkeypatch: pytest.MonkeyPatch) -> None:
    with things.upkeep() as connection:
        connection.execute("CREATE ROLE nobody_much")
    limited = Postgres(
        host=things.host,
        port=things.port,
        database=things.database,
        user=things.user,
        password=things.password,
        sslmode=things.sslmode,
        owner="nobody_much",
    )
    monkeypatch.setattr("gemma.plugins.load", lambda *_: {"things": limited})
    result = CliRunner().invoke(cli.app, ["vacuum", "things", "--apply"])

    assert result.exit_code == 1
    assert "permission denied" in result.stdout
    assert "were not vacuumed" in result.stderr


def test_a_server_without_tls_is_refused(things: Postgres) -> None:
    strict = Postgres(
        host=things.host,
        port=things.port,
        database=things.database,
        user="postgres",
        password=things.password,
    )

    with pytest.raises(psycopg.OperationalError):
        strict.reading()


def test_an_unknown_database(gemma: Callable[..., Result]) -> None:
    assert "Installed: things" in gemma("check", "others").stderr
