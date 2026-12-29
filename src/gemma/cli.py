"""The ``gemma`` command."""

import contextlib
import io
import json
import runpy
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, NoReturn

import jq  # ty: ignore[import-not-found] - An extension module with no types
import niquests
import typer

from gemma import log, plugins, services, sessions
from gemma.auth import SignInError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from gemma.services import Service

app = typer.Typer(help="API helper CLI", no_args_is_help=True, add_completion=False)
log_app = typer.Typer(help="Read the request log", no_args_is_help=True)
app.add_typer(log_app, name="log")


def _stop(reason: object) -> NoReturn:
    typer.echo(str(reason), err=True)
    raise typer.Exit(1)


def _split(text: str, separator: str) -> tuple[str, str]:
    name, found, value = text.partition(separator)
    if not found or not name:
        message = f"{text!r} is not name{separator}value."
        raise typer.BadParameter(message)
    return name, value


def _typed(value: str) -> Any:  # noqa: ANN401 - Any JSON scalar
    """Read ``true``, ``false``, ``null``, a whole number or ``@file``; anything else is a string."""
    if value.startswith("@"):
        return Path(value[1:]).read_text(encoding="utf-8")
    if value in {"true", "false", "null"} or value.removeprefix("-").isdecimal():
        try:
            return json.loads(value)
        except ValueError:  # Such as 007
            return value
    return value


def _find(target: str, path: str | None, default: str | None) -> tuple[Service, str]:
    """Return the service and full URL of ``SERVICE PATH``, of a URL, or of a path on the default service."""
    installed = plugins.services()
    if target.startswith("/") and path is None:
        if default is None:
            message = f"Name the service before {target}."
            raise typer.BadParameter(message)
        target, path = default, target
    if "://" in target:
        if path is not None:
            message = "Give a service and a path, or a full URL alone."
            raise typer.BadParameter(message)
        return services.by_url(installed, target), target
    service = services.by_name(installed, target)
    if path is None:
        message = f"Give a path on {service.name}, such as /."
        raise typer.BadParameter(message)
    return service, service.url(path)


def _pages(
    service: Service, first: niquests.Response, connected: niquests.Session, headers: dict[str, str]
) -> Iterator[niquests.Response]:
    """Yield an answer and every page after it."""
    response = first
    yield response
    while response.ok and (following := service.page_after(response)):
        response = connected.get(following, headers=headers)
        yield response


def _show(response: niquests.Response, query: Any, *, include: bool) -> None:  # noqa: ANN401 - jq ships no types
    if include:
        typer.echo(f"HTTP {response.status_code} {response.reason}")
        for name, value in response.headers.items():
            typer.echo(f"{name}: {value}")
        typer.echo()
    if query is not None and response.ok:
        for result in query.input_value(response.json()):
            typer.echo(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
        return
    text = response.text
    if text is None:
        sys.stdout.buffer.write(response.content or b"")
        return
    if sys.stdout.isatty():
        with contextlib.suppress(ValueError):
            text = json.dumps(response.json(), indent=2, ensure_ascii=False)
    if text:
        typer.echo(text)


@app.command()
def api(  # noqa: PLR0913 - One argument for each option
    ctx: typer.Context,
    target: Annotated[str, typer.Argument(metavar="SERVICE|URL", help="A service's name, or a full URL on its host")],
    path: Annotated[str | None, typer.Argument(help="The path, when a service is named")] = None,
    *,
    method: Annotated[str | None, typer.Option("--method", "-X", help="GET, or POST when there are fields")] = None,
    raw_field: Annotated[list[str] | None, typer.Option("--raw-field", "-f", help="A string, name=value")] = None,
    field: Annotated[
        list[str] | None,
        typer.Option("--field", "-F", help="name=value, where true, false, null, numbers and @file are read as such"),
    ] = None,
    header: Annotated[list[str] | None, typer.Option("--header", "-H", help="name:value")] = None,
    body: Annotated[str | None, typer.Option("--input", help="A file to send as the body, or - for stdin")] = None,
    paginate: Annotated[bool, typer.Option("--paginate", help="Get every page")] = False,
    query: Annotated[str | None, typer.Option("--jq", "-q", help="A jq expression to put the answer through")] = None,
    include: Annotated[bool, typer.Option("--include", "-i", help="Print the status and headers too")] = False,
) -> None:
    """Send one signed-in request, with the options of `gh api`.

    Fields are the query string of a GET, or of a request that has --input, and otherwise the JSON body.
    """
    try:
        service, url = _find(target, path, ctx.obj)
        fields: dict[str, Any] = dict(_split(text, "=") for text in raw_field or [])
        fields |= {name: _typed(value) for name, value in (_split(text, "=") for text in field or [])}
        headers = {name.strip(): value.strip() for name, value in (_split(text, ":") for text in header or [])}
        content = None
        if body is not None:
            content = sys.stdin.buffer.read() if body == "-" else Path(body).read_bytes()
            if "content-type" not in {name.lower() for name in headers}:
                headers["Content-Type"] = "application/json"
        verb = (method or ("POST" if fields or content is not None else "GET")).upper()
        if paginate and verb != "GET":
            _stop("--paginate is for a GET.")
        in_url = verb == "GET" or content is not None
        program = None if query is None else jq.compile(query)
        failed = False
        with sessions.connect(service) as connected:
            first = connected.request(
                verb,
                url,
                params={name: value if isinstance(value, str) else json.dumps(value) for name, value in fields.items()}
                if in_url
                else None,
                json=fields if fields and not in_url else None,
                data=content,
                headers=headers,
            )
            for response in _pages(service, first, connected, headers) if paginate else [first]:
                _show(response, program, include=include)
                failed = not response.ok
                if failed:
                    typer.echo(f"{service.name} answered {response.status_code}.", err=True)
    except (
        services.UnknownServiceError,
        plugins.PluginError,
        SignInError,
        niquests.RequestException,
        OSError,
        ValueError,
    ) as error:
        _stop(error)
    if failed:
        raise typer.Exit(1)


@app.command(context_settings={"allow_interspersed_args": False})
def run(
    script: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="A Python file")],
    arguments: Annotated[list[str] | None, typer.Argument(help="Passed to the script")] = None,
) -> None:
    """Run a script where `import gemma` and every installed plugin work."""
    sys.argv = [str(script), *(arguments or [])]
    sys.path.insert(0, str(script.resolve().parent))
    runpy.run_path(str(script), run_name="__main__")


@log_app.command(name="list")
def list_(last: Annotated[int, typer.Option("--last", "-n", min=1, help="How many")] = 20) -> None:
    """Print the newest requests, one on each line."""
    for entry in log.newest(last):
        outcome = entry.error or entry.status or "done"
        typer.echo(
            f"{entry.id}  {entry.sent_at}  {entry.source}  {entry.service}  {entry.method} {entry.url}"
            f"  {outcome}  {entry.milliseconds} ms"
        )


@log_app.command()
def show(number: Annotated[int, typer.Argument(help="A number from `gemma log list`")]) -> None:
    """Print what a request sent to stderr and what came back to stdout."""
    found = log.bodies(number)
    if found is None:
        _stop(f"There is no request {number}.")
    sent, received = found
    if sent is not None:
        typer.echo(sent, err=True)
    if received is not None:
        typer.echo(received)


@log_app.command(name="path")
def path_() -> None:
    """Print where the log is."""
    typer.echo(log.path())


def build() -> typer.Typer:
    """Return the command with every installed plugin's own commands on it."""
    built = typer.Typer(help=app.info.help, no_args_is_help=True, add_completion=False)
    built.add_typer(app)
    own = typer.main.get_group(app).commands
    for name, command in plugins.commands().items():
        if name in own:
            message = f"A plugin's command cannot be named {name!r}, which Gemma has."
            raise plugins.PluginError(message)
        built.add_typer(command, name=name)
    return built


def main(name: str = "gemma", default_service: str | None = None) -> None:
    """Run the command.

    A package that installs Gemma under a name of its own calls this with that name, which gives it
    a log of its own, and with the service that a path alone is for.
    """
    if isinstance(sys.stdout, io.TextIOWrapper):
        # Windows gives a pipe a code page that cannot hold every character an API answers with.
        sys.stdout.reconfigure(encoding="utf-8")
    log.keep_for(name)
    try:
        command = build()
    except plugins.PluginError as error:
        sys.exit(str(error))
    command(prog_name=name, obj=default_service)
