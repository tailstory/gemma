# Gemma

Signed-in requests to any API, from the command line or a script.

Gemma knows no API by itself. A plugin adds one, with its address and how to sign in, and Gemma does the rest: signing, renewing an expired sign-in, paging, trying again and keeping a log.

```bash
gemma api things /orders --paginate --jq '.[].id'
gemma api things /orders -f name=Widget -F count=3   # fields are POSTed as JSON
gemma api https://api.example.com/v1/orders/7        # a full URL finds its service

gemma run script.py --its-own --options              # a script, with every plugin at hand

gemma log list                                       # what was sent
gemma log show 12                                    # and what came back
gemma log runs                                       # what was run
gemma log printed                                    # and what the newest one printed

gemma services                                       # what the installed plugins can reach
```

`gemma api` takes the options of `gh api`. In a script, a request that fails raises, with the answer in the message:

```python
from gemma import session

things = session("things")
print(things.get("/orders/7").json())

for order in things.items("/orders", status="open"):  # every page of a list
    print(order["id"])
```

`change` and `remove` PATCH and DELETE a record. They read it first and send its `ETag` back as `If-Match`, so a server that checks it refuses when someone else changed the record in between:

```python
things.change("/orders/7", {"status": "closed"})
```

An API that only one script calls needs no plugin. Give `session` the service itself:

```python
from gemma import Service, session

shop = session(Service("shop", "https://shop.example.com"))
```

Every request, sign-in and command says how long it took, on stderr. One that is still going says so, so a slow answer never looks like a stall. `timed` does the same for a step of a script's own:

```python
from gemma import timed

with timed("match the items"):
    match(items)
```

## Choose your plugins

Gemma is only the harness, and every plugin is optional. These are in [`plugins/`](plugins), each a package of its own:

| Package | Adds |
| --- | --- |
| [`tailstory-gemma-azure`](plugins/azure) | Microsoft Entra sign-in for other plugins, through the Azure CLI |
| [`tailstory-gemma-postgres`](plugins/postgres) | `gemma postgres`: read-only queries, a health check and a vacuum |

List the ones you want in a project, beside any you write yourself:

```toml
[project]
name = "things"
version = "0.1.0"
requires-python = ">=3.14"
dependencies = ["tailstory-gemma", "tailstory-gemma-postgres"]

[project.scripts]
gemma = "gemma.cli:main"

[tool.uv.sources]
tailstory-gemma = { url = "https://github.com/tailstory/gemma/archive/COMMIT.zip" }
tailstory-gemma-postgres = { url = "https://github.com/tailstory/gemma/archive/COMMIT.zip", subdirectory = "plugins/postgres" }
```

`COMMIT` is the full id of the commit to use, the same on every line. The links are to zip files because this repository uses SHA-256 commit ids, which uv cannot read through `git`.

`uv tool install .` in that project then installs the command with those plugins.

## Write a plugin

A plugin is a Python package with a `Plugin` that lists its services:

```python
from gemma import ApiKey, Plugin, Service

things = Service("things", "https://api.example.com/v1", ApiKey("API-Key", get_key))

plugin = Plugin(services=[things])
```

```toml
[project.entry-points."gemma.plugins"]
things = "things_plugin:plugin"
```

`get_key` is any function that returns the secret. It is called on the first request, and again when the service answers 401. `from_environment("THINGS_KEY")` returns one that is in an environment variable, or says to set it.

| Sign-in | For |
| --- | --- |
| `Bearer(get_token)` | A token in `Authorization` |
| `ApiKey("API-Key", get_key)` | A secret in a header of its own |
| `Basic(get_login)` | A name and a password. `get_login` returns the two. |
| `CookieLogin(log_in, expired)` | A login that sets cookies. `log_in` returns them, and `expired` recognizes a signed-out answer. |

For any other sign-in, write a class with the three methods of `gemma.Auth`.

A service can also have `headers` to send every time. For an API that does not page with a `Link` header, `next_page` is a function that returns the next page's URL, and `by_offset()` makes one for answers such as `{"items": [...], "total": 90, "offset": 0}`. `by_page()` makes one for answers that number their pages, such as `{"page": 1, "pages": 9}`. When a list's rows are under a key, `rows` names it, or is a function that takes them out of an answer. `read_only=True` refuses anything that is not a GET or a HEAD. `http1=True` is for a server that turns HTTP/2 away.

### Commands

`Plugin(commands={"order": app})` adds a [Typer](https://typer.tiangolo.com) app as `gemma order`. What it prints is in the log.

`stop(reason)` ends a command that cannot go on. `report(lines, apply=apply)` is for one that changes something only when it is given `--apply`: it prints each line, says when nothing was changed, and turns an error into a message. A sign-in that fails is a message in any command.

```python
from gemma import report, session


def cancel(number: int, *, apply: bool) -> Iterator[str]:
    order = session("things").get(f"/orders/{number}").json()
    yield f"Cancel {number} for {order['customer']}"
    if apply:
        session("things").delete(f"/orders/{number}")


@app.command(name="cancel")
def cancel_(number: int, *, apply: Annotated[bool, typer.Option("--apply")] = False) -> None:
    report(cancel(number, apply=apply), apply=apply)
```

### A name of your own

A package that brings Gemma and its plugins together can call the command something else, and give it a service for paths alone, so `things api /orders/7` works:

```python
from gemma import cli


def main() -> None:
    cli.main("things", default_service="things")
```

```toml
[project.scripts]
things = "things_plugin:main"
```

## The log

Every request goes in one SQLite file for 30 days: the URL, both bodies, the status and the time it took. Headers are left out, and so are the credentials Gemma adds to them.

Every script and plugin command is there too: its arguments, what it printed and how it ended.

The bodies and the output are kept as they are, so treat the file as you would the data in it.

A command with a name of its own has a log of its own.

`gemma log path` prints where it is, and the `GEMMA_LOG` environment variable moves it.

## Install

Gemma is not on PyPI, where `gemma` is a different project. Without a project of plugins, install it with `--with`:

```bash
uv tool install https://github.com/tailstory/gemma/archive/COMMIT.zip --with <plugin>
```

## License

Copyright 2026 Tailstory. [Apache 2.0](LICENSE).
