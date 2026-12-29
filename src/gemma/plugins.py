"""Installed plugins."""

from dataclasses import dataclass
from functools import cache
from importlib.metadata import entry_points
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from gemma.services import Service

GROUP = "gemma.plugins"


class PluginError(RuntimeError):
    """An installed plugin cannot be used."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Plugin:
    """What a package adds to Gemma. Its entry point in the ``gemma.plugins`` group names one of these."""

    services: Sequence[Service] = ()


@cache
def services() -> dict[str, Service]:
    """Return every installed plugin's services by name."""
    found: dict[str, Service] = {}
    for entry in entry_points(group=GROUP):
        try:
            plugin = entry.load()
        except Exception as error:
            message = f"The plugin {entry.name!r} did not load: {error!r}"
            raise PluginError(message) from error
        if not isinstance(plugin, Plugin):
            message = f"The plugin {entry.name!r} is {entry.value}, which is not a gemma.Plugin."
            raise PluginError(message)
        for service in plugin.services:
            if service.name in found:
                message = f"Two services are named {service.name!r}; the plugin {entry.name!r} adds the second."
                raise PluginError(message)
            found[service.name] = service
    return found
