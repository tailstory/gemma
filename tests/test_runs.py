"""Logging what a command prints."""

import sqlite3
import sys
from typing import TYPE_CHECKING

import pytest
import typer

from gemma import ApiKey, Service, SignInError, log, report, session
from gemma.cli import main
from gemma.log import Line

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from tests.conftest import Api


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch, install: Callable[..., None], api: Api) -> Callable[..., int]:
    """Run the command with these arguments, and return its exit code."""
    commands = typer.Typer()

    @commands.command()
    def change(*, apply: bool = False) -> None:
        def lines() -> Iterable[str]:
            yield "1 thing"
            if apply:
                message = "It is locked."
                raise ValueError(message)

        report(lines(), apply=apply)

    @commands.command()
    def fetch() -> None:
        session("things").get("/a")

    install(Service("things", api.url), commands={"things": commands})
    monkeypatch.setattr(log, "_command", "gemma")

    def run(*arguments: str) -> int:
        monkeypatch.setattr("sys.argv", ["gemma", *arguments])
        with pytest.raises(SystemExit) as stopped:
            main()
        assert isinstance(stopped.value.code, int)
        return stopped.value.code

    return run


def test_a_dry_run_says_so(ran: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert ran("things", "change") == 0

    (run,) = log.runs(5)
    assert (run.command, run.exit_code) == ("things change", 0)
    lines = log.printed(run.id)
    assert lines is not None
    assert [line.stream for line in lines] == ["stdout", "stderr"]
    shown = capsys.readouterr()
    assert shown.out == "1 thing\n"
    assert "--apply" in shown.err

    ran("log", "printed")

    again = capsys.readouterr()
    assert again.out == shown.out
    assert again.err in shown.err
    assert len(log.runs(5)) == 1


def test_a_change_that_fails_says_why(ran: Callable[..., int]) -> None:
    assert ran("things", "change", "--apply") == 1

    assert log.runs(1)[0].exit_code == 1
    assert log.printed(1) == [Line("stdout", "1 thing"), Line("stderr", "It is locked.")]


def test_a_failed_sign_in_is_a_message(
    install: Callable[..., None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refuse() -> str:
        message = "Sign in first."
        raise SignInError(message)

    install(Service("things", "http://127.0.0.1:1", ApiKey("API-Key", refuse)))
    script = tmp_path / "script.py"
    script.write_text("from gemma import session\nsession('things').get('/a')\n")
    monkeypatch.setattr("sys.argv", ["gemma", "run", str(script)])

    with pytest.raises(SystemExit, match="Sign in first"):
        main()

    lines = log.printed(1)
    assert lines is not None
    assert lines[-1] == Line("stderr", "Sign in first.")


def test_a_run_has_its_requests(ran: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    ran("api", "things", "/before")
    ran("things", "fetch")
    ran("api", "things", "/after")

    assert [run.command for run in log.runs(5)] == ["things fetch"]
    assert len(log.newest(5)) == 3
    capsys.readouterr()
    ran("log", "list", "--run", "1")
    (line,) = capsys.readouterr().out.splitlines()
    assert "/a " in line


@pytest.mark.usefixtures("ran")
def test_a_script_that_raises_keeps_its_traceback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    script = tmp_path / "script.py"
    script.write_text("print('10%\\r20%\\r\\n\\x1b[31mred\\x1b[0m', end='')\nraise RuntimeError('oh no')\n")
    monkeypatch.setattr("sys.argv", ["gemma", "run", str(script)])

    with pytest.raises(RuntimeError):
        main()

    (run,) = log.runs(5)
    assert run.exit_code == 1
    lines = log.printed(run.id)
    assert lines is not None
    assert lines[:2] == [Line("stdout", "20%"), Line("stdout", "red")]
    assert lines[-1] == Line("stderr", "RuntimeError: oh no")

    monkeypatch.setattr("sys.argv", ["gemma", "run", str(script)])
    script.write_text("import sys\nsys.exit('not today')\n")
    with pytest.raises(SystemExit):
        main()
    assert log.printed(run.id + 1) == [Line("stderr", "not today")]


def test_a_log_that_cannot_be_written_does_not_stop_a_command(
    ran: Callable[..., int], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def full(*_: object) -> None:
        message = "disk full"
        raise sqlite3.OperationalError(message)

    monkeypatch.setattr(log.Run, "add", full)

    assert ran("things", "change") == 0
    shown = capsys.readouterr()
    assert shown.out == "1 thing\n"
    assert shown.err.count("disk full") == 1

    monkeypatch.setenv("GEMMA_LOG", str(log.path().parent))
    assert ran("things", "change") == 0
    assert "not logged" in capsys.readouterr().err


def test_old_runs_go_with_what_they_printed(ran: Callable[..., int], monkeypatch: pytest.MonkeyPatch) -> None:
    ran("things", "change")
    with sqlite3.connect(log.path()) as connection:
        connection.execute("UPDATE runs SET started_at = '2020-01-01'")
    monkeypatch.setattr(log, "_cleaned", set())

    assert not log.runs(5)
    with sqlite3.connect(log.path()) as connection:
        assert connection.execute("SELECT count(*) FROM printed").fetchone() == (0,)


def test_a_log_from_before_there_were_runs(ran: Callable[..., int]) -> None:
    with sqlite3.connect(log.path()) as connection:
        connection.execute(
            "CREATE TABLE requests (id INTEGER PRIMARY KEY, sent_at TEXT, source TEXT, service TEXT, method TEXT,"
            " url TEXT, request_body TEXT, status INTEGER, milliseconds INTEGER, response_body TEXT, error TEXT)"
        )
        connection.execute("INSERT INTO requests (sent_at, source) VALUES ('2999-01-01', 'old')")

    ran("things", "fetch")

    assert [entry.source for entry in log.newest(5)] == ["old", "gemma"]
    assert len(log.newest(5, run=1)) == 1


def test_streams_are_given_back(ran: Callable[..., int]) -> None:
    before = sys.stdout, sys.stderr
    ran("things", "change")

    assert (sys.stdout, sys.stderr) == before
