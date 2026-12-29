"""Keeping what a command prints."""

import re
import sqlite3
import sys
import traceback
from contextlib import contextmanager
from threading import RLock
from typing import TYPE_CHECKING, Any, TextIO, cast

from gemma import log, timing

if TYPE_CHECKING:
    from collections.abc import Generator

STYLE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
"""A terminal's codes for color and moving about."""


class _Kept:
    """A stream that is written to as before, with each whole line kept too."""

    def __init__(self, name: str, inner: TextIO, recorder: _Recorder) -> None:
        self._name = name
        self._inner = inner
        self._recorder = recorder
        self._unfinished = ""

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401 - Whatever the stream has
        if name == "buffer" and self._inner.isatty():
            # Click writes past this to a Windows console when it can reach the console's buffer.
            raise AttributeError(name)
        return getattr(self._inner, name)

    def write(self, text: str) -> int:
        """Write, and keep the lines that are now whole."""
        timing.clear()
        count = self._inner.write(text)
        with self._recorder.lock:
            *lines, self._unfinished = (self._unfinished + text).split("\n")
            for line in lines:
                self._keep(line)
        return count

    def writelines(self, lines: list[str]) -> None:
        """Write each."""
        for line in lines:
            self.write(line)

    def finish(self) -> None:
        """Keep a last line that did not end."""
        if self._unfinished:
            self._keep(self._unfinished)
            self._unfinished = ""

    def _keep(self, line: str) -> None:
        # A progress bar draws itself again after each return, so only its last state is a line.
        self._recorder.add(log.Line(self._name, STYLE.sub("", line.rstrip("\r").rpartition("\r")[2])))


class _Recorder:
    """Adds lines to a run until the log cannot be written, which is only a warning."""

    def __init__(self, run: log.Run, warnings: TextIO) -> None:
        self.lock = RLock()
        self._run: log.Run | None = run
        self._warnings = warnings

    def add(self, line: log.Line) -> None:
        if self._run is None:
            return
        try:
            self._run.add(line)
        except sqlite3.Error as error:
            self._stop(error)

    def finish(self, exit_code: int) -> None:
        if self._run is None:
            return
        try:
            self._run.finish(exit_code)
        except sqlite3.Error as error:
            self._stop(error)
        else:
            self._run.close()
            self._run = None

    def _stop(self, error: sqlite3.Error) -> None:
        if self._run is not None:
            self._run.close()
            self._run = None
        self._warnings.write(f"What the command prints is no longer logged: {error}\n")


@contextmanager
def recorded(command: str) -> Generator[None]:
    """Log a command with everything it prints and how it ends."""
    stdout, stderr = sys.stdout, sys.stderr
    try:
        recorder = _Recorder(log.Run(command), stderr)
    except (sqlite3.Error, OSError) as error:
        stderr.write(f"The command is not logged: {error}\n")
        yield
        return
    kept = _Kept("stdout", stdout, recorder), _Kept("stderr", stderr, recorder)
    sys.stdout, sys.stderr = (cast("TextIO", stream) for stream in kept)
    exit_code = 1
    # Python prints what stopped the command only after this, so it is added here.
    reason = ""
    try:
        yield
        exit_code = 0
    except SystemExit as stopped:
        if stopped.code is None or isinstance(stopped.code, int):
            exit_code = stopped.code or 0
        else:
            reason = str(stopped.code)
        raise
    except BaseException:
        reason = traceback.format_exc()
        raise
    finally:
        sys.stdout, sys.stderr = stdout, stderr
        with recorder.lock:
            for stream in kept:
                stream.finish()
            for line in reason.splitlines():
                recorder.add(log.Line("stderr", line))
            recorder.finish(exit_code)
