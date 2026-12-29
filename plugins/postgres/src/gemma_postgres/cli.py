"""``gemma postgres``."""

import sys
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import psycopg
import typer

from gemma import SignInError, plugins
from gemma_postgres import check as health
from gemma_postgres import vacuum as upkeep
from gemma_postgres.database import Postgres

if TYPE_CHECKING:
    from collections.abc import Generator

GROUP = "gemma_postgres.databases"

app = typer.Typer(help="Read a Postgres database, and look after it", no_args_is_help=True)

Name = Annotated[str, typer.Argument(metavar="DATABASE", help="A database's name")]


@contextmanager
def _database(name: str) -> Generator[Postgres]:
    """Give the database with this name, and say what went wrong instead of raising."""
    try:
        databases = plugins.load(GROUP, Postgres)
        if name not in databases:
            sys.stderr.write(f"There is no database named {name!r}. Installed: {', '.join(databases) or 'none'}.\n")
            raise typer.Exit(1)
        yield databases[name]
    except (plugins.PluginError, SignInError, upkeep.VacuumError, psycopg.Error) as error:
        sys.stderr.write(f"{error}\n")
        raise typer.Exit(1) from error


@app.command()
def query(
    name: Name,
    statement: Annotated[str, typer.Argument(help="One SQL statement, or @file")],
) -> None:
    """Run one read-only SQL statement and print its rows."""
    sql = Path(statement[1:]).read_text(encoding="utf-8") if statement.startswith("@") else statement
    with _database(name) as database:
        with database.reading() as connection:
            answer = database.query(connection, sql)
        for line in answer.lines():
            typer.echo(line)


@app.command()
def check(name: Name) -> None:
    """Print what is stale, wasted, missing or about to run out. It reads no tables."""
    with _database(name) as database:
        for line in health.report(database):
            typer.echo(line)


@app.command()
def vacuum(
    name: Name,
    *,
    apply: Annotated[bool, typer.Option("--apply", help="Vacuum the tables; without it, list them")] = False,
) -> None:
    """Vacuum and analyze every table, for after a restore or a large import."""
    with _database(name) as database:
        for line in upkeep.vacuum(database, apply=apply):
            typer.echo(line)
        if not apply:
            typer.echo("Nothing was changed. Pass --apply to vacuum them.", err=True)
