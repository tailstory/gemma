"""Installed plugins."""

from dataclasses import dataclass, field
from functools import cache
from importlib.metadata import entry_points
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from typer import Typer

    from gemma.services import Service

GROUP = "gemma.plugins"


class PluginError(RuntimeError):
    """An installed plugin cannot be used."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Plugin:
    """What a package adds to Gemma. Its entry point in the ``gemma.plugins`` group names one of these.

    ``commands`` are Typer apps by the name each gets on the command line.
    """

    services: Sequence[Service] = ()
    commands: Mapping[str, Typer] = field(default_factory=dict)


def load[T](group: str, kind: type[T]) -> dict[str, T]:
    """Return what installed packages' entry points in a group name, each of which has to be a ``kind``.

    A plugin that others can add to reads a group of its own with this.
    """
    found: dict[str, T] = {}
    for entry in entry_points(group=group):
        try:
            value = entry.load()
        except Exception as error:
            message = f"{entry.name!r} in {group} did not load: {error!r}"
            raise PluginError(message) from error
        if not isinstance(value, kind):
            message = f"{entry.name!r} in {group} is {entry.value}, which is not a {kind.__name__}."
            raise PluginError(message)
        if entry.name in found:
            message = f"Two packages add {entry.name!r} to {group}."
            raise PluginError(message)
        found[entry.name] = value
    return found


@cache
def installed() -> dict[str, Plugin]:
    """Return every installed plugin by its entry point's name."""
    return load(GROUP, Plugin)


def _by_name[T](what: str, added: Iterable[tuple[str, str, T]]) -> dict[str, T]:
    """Return what the plugins add by name, where no two may share one."""
    found: dict[str, T] = {}
    for plugin, name, value in added:
        if name in found:
            message = f"Two {what} are named {name!r}; the plugin {plugin!r} adds the second."
            raise PluginError(message)
        found[name] = value
    return found


def services() -> dict[str, Service]:
    """Return every plugin's services by name."""
    return _by_name(
        "services", ((name, one.name, one) for name, plugin in installed().items() for one in plugin.services)
    )


def commands() -> dict[str, Typer]:
    """Return every plugin's commands by name."""
    return _by_name(
        "commands",
        ((name, command, app) for name, plugin in installed().items() for command, app in plugin.commands.items()),
    )
