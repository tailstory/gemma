"""Saying how long things take."""

import io
from threading import Event

import pytest

from gemma import timed, timing


class Terminal(io.StringIO):
    """A stream that says it is a terminal."""

    def isatty(self) -> bool:
        """Say so."""
        return True


def test_a_step_says_how_long_it_took(capsys: pytest.CaptureFixture[str]) -> None:
    with timed("count"):
        pass

    printed = capsys.readouterr()
    assert printed.err.split() == ["0.00", "s", "count"]
    assert not printed.out


def test_a_step_that_fails_says_with_what(capsys: pytest.CaptureFixture[str]) -> None:
    message = "no"
    with pytest.raises(ValueError, match="no"), timed("count"):
        raise ValueError(message)

    assert capsys.readouterr().err.endswith("count ValueError\n")


def test_a_slow_step_says_it_is_still_going(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(timing, "IN_A_FILE", 0.01)

    with timed("count"):
        Event().wait(0.1)

    assert "count, still going\n" in capsys.readouterr().err


def test_a_terminal_line_is_taken_away_before_anything_else(monkeypatch: pytest.MonkeyPatch) -> None:
    screen = Terminal()
    monkeypatch.setattr("sys.stderr", screen)
    monkeypatch.setattr(timing, "ON_A_TERMINAL", 0.01)

    with timed("count"):
        Event().wait(0.1)

    *_, blanked, last = screen.getvalue().split("\r")
    assert not blanked.strip()
    assert last.endswith("count\n")


@pytest.mark.parametrize(("seconds", "text"), [(0.123, "0.12 s"), (59.5, "59.50 s"), (184, "3 min 04 s")])
def test_a_duration(seconds: float, text: str) -> None:
    assert timing.spelled(seconds) == text
