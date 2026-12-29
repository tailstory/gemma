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
```

`gemma api` takes the options of `gh api`. In a script, a request that fails raises, with the answer in the message:

```python
from gemma import session

things = session("things")
print(things.get("/orders/7").json())
```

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

`get_key` is any function that returns the secret. It is called on the first request, and again when the service answers 401.

| Sign-in | For |
| --- | --- |
| `Bearer(get_token)` | A token in `Authorization` |
| `ApiKey("API-Key", get_key)` | A secret in a header of its own |
| `CookieLogin(log_in, expired)` | A login that sets cookies. `log_in` returns them, and `expired` recognizes a signed-out answer. |

`AzureCli(tenant=..., scope=...)` is a ready-made `get_token` for Microsoft Entra. For anything else, write a class with the three methods of `gemma.Auth`.

A service can also have `headers` to send every time, and a `next_page` function for an API that does not page with a `Link` header.

## The log

Every request goes in one SQLite file for 30 days: the URL, both bodies, the status and the time it took. Headers are left out, and so are the credentials Gemma adds to them. The bodies are kept as they are, so treat the file as you would the data in it.

`gemma log path` prints where it is, and the `GEMMA_LOG` environment variable moves it.

## Install

Gemma is not on PyPI, where `gemma` is a different project. Install it with its plugins:

```bash
uv tool install git+https://github.com/tailstory/gemma --with <plugin>
```

## License

Copyright 2026 Tailstory. [Apache 2.0](LICENSE).
