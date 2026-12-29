"""How a command says what it did."""

from typing import TYPE_CHECKING, NoReturn

import niquests
import typer

from gemma.auth import SignInError

if TYPE_CHECKING:
    from collections.abc import Iterable


def stop(reason: object) -> NoReturn:
    """Print why the command cannot go on, and exit non-zero."""
    typer.echo(str(reason), err=True)
    raise typer.Exit(1)


def report(lines: Iterable[str], *, apply: bool) -> None:
    """Print the lines of a change as it is made, or of what ``--apply`` would change.

    The change stops the command when it raises a ``ValueError``, a ``LookupError`` with a message
    of its own, or what a request or a sign-in raises.
    """
    try:
        for line in lines:
            typer.echo(line)
    except KeyError, IndexError:
        raise
    except (LookupError, ValueError, SignInError, niquests.RequestException) as error:
        stop(error)
    if not apply:
        typer.echo("Nothing was changed. Pass --apply to make the changes.", err=True)
