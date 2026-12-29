"""Finding installed plugins."""

from importlib.metadata import EntryPoint
from typing import TYPE_CHECKING

import pytest

from gemma import Plugin, Service, plugins

if TYPE_CHECKING:
    from collections.abc import Iterator

first = Plugin(services=[Service("a", "https://a.example"), Service("b", "https://b.example")])
second = Plugin(services=[Service("a", "https://elsewhere.example")])
not_a_plugin = "text"


@pytest.fixture(autouse=True)
def _forget() -> Iterator[None]:
    plugins.installed.cache_clear()
    yield
    plugins.installed.cache_clear()


def installed(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    entries = [EntryPoint(name, f"{__name__}:{name}", plugins.GROUP) for name in names]
    monkeypatch.setattr(plugins, "entry_points", lambda group: [entry for entry in entries if entry.group == group])


def test_services_come_from_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    installed(monkeypatch, "first")

    assert set(plugins.services()) == {"a", "b"}


@pytest.mark.parametrize("names", [("first", "second"), ("not_a_plugin",), ("missing",)])
def test_a_plugin_that_cannot_be_used_is_named(monkeypatch: pytest.MonkeyPatch, names: tuple[str, ...]) -> None:
    installed(monkeypatch, *names)

    with pytest.raises(plugins.PluginError, match=names[-1]):
        plugins.services()
