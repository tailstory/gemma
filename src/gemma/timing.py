"""Saying how long each thing takes, and that it is still going."""

import shutil
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Event, RLock, Thread
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

ON_A_TERMINAL = 1.0
"""Seconds between the times a terminal's last line is drawn again."""

IN_A_FILE = 10.0
"""Seconds between lines anywhere else, where each one stays."""

MINUTE = 60


@dataclass(slots=True, eq=False)
class Step:
    """Something that takes time. ``outcome`` is added to its line once it is done."""

    what: str
    outcome: str = ""
    started: float = field(default_factory=time.perf_counter)

    def seconds(self) -> float:
        """Return how long it has taken."""
        return time.perf_counter() - self.started


_running: list[Step] = []
_lock = RLock()
_drawn = 0


def spelled(seconds: float) -> str:
    """Return a duration as a person reads it."""
    if seconds < MINUTE:
        return f"{seconds:.2f} s"
    minutes, rest = divmod(round(seconds), MINUTE)
    return f"{minutes} min {rest:02} s"


def clear() -> None:
    """Take away the line that says what is still going, so something else can be printed."""
    global _drawn
    with _lock:
        if _drawn:
            width, _drawn = _drawn, 0
            sys.stderr.write(f"\r{' ' * width}\r")
            sys.stderr.flush()


def _say(seconds: str, what: str) -> None:
    with _lock:
        clear()
        sys.stderr.write(f"{seconds:>10}  {what}\n")
        sys.stderr.flush()


def _draw(line: str) -> None:
    global _drawn  # noqa: PLW0603 - There is one terminal
    with _lock:
        clear()
        # A line that wraps cannot be drawn over.
        line = line[: shutil.get_terminal_size().columns - 1]
        sys.stderr.write(line)
        sys.stderr.flush()
        _drawn = len(line)


def _watch(step: Step, done: Event) -> None:
    terminal = sys.stderr.isatty()
    while not done.wait(ON_A_TERMINAL if terminal else IN_A_FILE):
        with _lock:
            if done.is_set() or not _running or _running[-1] is not step:
                continue
            if terminal:
                _draw(f"{step.seconds():>8.0f} s  {step.what} ...")
            else:
                _say(f"{step.seconds():.0f} s", f"{step.what}, still going")


@contextmanager
def timed(what: str) -> Generator[Step]:
    """Print to stderr how long something took, and until then that it is still going."""
    step = Step(what)
    done = Event()
    with _lock:
        _running.append(step)
    Thread(target=_watch, args=(step, done), daemon=True).start()
    try:
        yield step
    except BaseException as error:
        step.outcome = step.outcome or type(error).__name__
        raise
    finally:
        with _lock:
            done.set()
            _running.remove(step)
            _say(spelled(step.seconds()), f"{step.what} {step.outcome}".rstrip())


@contextmanager
def total() -> Generator[None]:
    """Print to stderr how long everything took."""
    step = Step("in all")
    try:
        yield
    finally:
        _say(spelled(step.seconds()), step.what)
