"""The command, against the stand-in."""

import json
from typing import TYPE_CHECKING

import pytest
import typer
from typer.testing import CliRunner, Result

from gemma import Service, log
from gemma.cli import app, build, main
from gemma.plugins import PluginError
from tests.conftest import Answer, Received

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.conftest import Api


def gemma(*arguments: str, stdin: str | None = None) -> Result:
    return CliRunner().invoke(app, arguments, input=stdin)


@pytest.fixture
def things(api: Api, install: Callable[..., None]) -> Api:
    install(Service("things", f"{api.url}/v1"))
    return api


def test_a_service_and_a_path(things: Api) -> None:
    result = gemma("api", "things", "/a", "-X", "GET", "-f", "size=2")

    assert json.loads(result.stdout) == {"ok": True}
    assert things.received[0].path == "/v1/a?size=2"


def test_a_url_finds_its_service(things: Api) -> None:
    assert gemma("api", f"{things.url}/v1/a").exit_code == 0
    assert things.received[0].path == "/v1/a"


@pytest.mark.parametrize("arguments", [["https://elsewhere.example/a"], ["others", "/a"], ["things"], ["/a"]])
def test_nothing_is_sent_when_no_service_fits(things: Api, arguments: list[str]) -> None:
    result = gemma("api", *arguments)

    assert result.exit_code != 0
    assert not result.stdout
    assert not things.received


def test_no_plugins(install: Callable[..., None]) -> None:
    install()

    assert "No plugin" in gemma("api", "things", "/a").stderr


def test_fields_are_the_json_body(things: Api, tmp_path: Path) -> None:
    note = tmp_path / "note.txt"
    note.write_text("hello")
    gemma(
        "api", "things", "/a", "-f", "code=1", "-F", "count=1", "-F", "on=true", "-F", "zip=007", "-F", f"note=@{note}"
    )

    assert things.received[0].method == "POST"
    assert json.loads(things.received[0].body) == {"code": "1", "count": 1, "on": True, "zip": "007", "note": "hello"}


def test_a_body_from_stdin(things: Api) -> None:
    gemma("api", "things", "/a", "-X", "put", "--input", "-", "-H", "If-Match: 3", "-f", "dry=1", stdin='{"b": 1}')

    (request,) = things.received
    assert (request.method, request.path, request.body) == ("PUT", "/v1/a?dry=1", '{"b": 1}')
    assert request.headers["if-match"] == "3"
    assert request.headers["content-type"] == "application/json"


def test_every_page_through_jq(things: Api) -> None:
    def answer(request: Received) -> Answer:
        if "page=2" in request.path:
            return Answer(body=[{"id": "c"}])
        return Answer(body=[{"id": "a"}, {"id": "b"}], headers={"Link": '</v1/a?page=2>; rel="next"'})

    things.answer = answer

    assert gemma("api", "things", "/a", "--paginate", "--jq", ".[].id").stdout.split() == ["a", "b", "c"]


def test_a_failure_prints_the_answer_and_exits_non_zero(things: Api) -> None:
    things.answer = lambda _: Answer(404, {"detail": "gone"})
    result = gemma("api", "things", "/a", "--jq", ".id")

    assert result.exit_code == 1
    assert json.loads(result.stdout) == {"detail": "gone"}
    assert "404" in result.stderr


def test_a_script_has_the_services(things: Api, tmp_path: Path) -> None:
    script = tmp_path / "script.py"
    script.write_text(
        "import sys\nfrom gemma import session\nprint(session('things').get(sys.argv[1]).json(), sys.argv[2:])\n"
    )
    result = gemma("run", str(script), "/a", "--loud")

    assert result.stdout == "{'ok': True} ['--loud']\n"
    assert things.received[0].path == "/v1/a"
    assert log.newest(1)[0].source == "script.py"


def test_the_log_prints_what_came_back(things: Api) -> None:
    gemma("api", "things", "/a", "-f", "b=1", "-X", "POST")

    assert f"POST {things.url}/v1/a" in gemma("log", "list").stdout
    shown = gemma("log", "show", "1")
    assert json.loads(shown.stdout) == {"ok": True}
    assert json.loads(shown.stderr) == {"b": "1"}
    assert gemma("log", "show", "9").exit_code == 1


def test_a_command_of_another_name(things: Api, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GEMMA_LOG")
    monkeypatch.setattr("platformdirs.user_data_path", lambda name, **_: tmp_path / name)
    monkeypatch.setattr("sys.argv", ["other", "api", "/a"])
    monkeypatch.setattr(log, "_command", "gemma")

    with pytest.raises(SystemExit) as stopped:
        main("other", default_service="things")

    assert stopped.value.code == 0
    assert things.received[0].path == "/v1/a"
    assert (tmp_path / "other" / "log.db").exists()


def test_a_plugin_adds_commands(install: Callable[..., None]) -> None:
    greetings = typer.Typer()

    @greetings.command()
    def hello(name: str) -> None:
        typer.echo(f"Hello, {name}")

    @greetings.command()
    def goodbye() -> None:
        pass

    install(commands={"greet": greetings})
    runner = CliRunner()

    assert runner.invoke(build(), ["greet", "hello", "you"]).stdout == "Hello, you\n"
    assert runner.invoke(build(), ["log", "path"]).stdout.strip() == str(log.path())


def test_a_plugin_cannot_replace_a_command(install: Callable[..., None]) -> None:
    install(commands={"log": typer.Typer()})

    with pytest.raises(PluginError, match="log"):
        build()
