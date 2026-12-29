# Gemma

Rules for every Tailstory repository are at [docs.tailstory.dev/conventions](https://docs.tailstory.dev/conventions/). Usage is in [README.md](README.md).

## Checks

```bash
uv sync --locked --all-packages --group dev --group tests
uv run nox -s lints
uv run nox -s tests
```

The database tests need a Postgres server whose `postgres` password is `gemma`. `GEMMA_TEST_POSTGRES` says where it is, as `host:port`, and without it they are skipped.

```bash
docker run --rm --detach --publish 5432:5432 --env POSTGRES_PASSWORD=gemma postgres:18
```

## Rules

- **The harness is `src/gemma/`, and everything else is a plugin.** What only some people need goes in a package of its own under `plugins/`, and the harness never imports one.
- **Gemma names no API.** An address, a tenant or the shape of one API's answers belongs in that API's plugin.
- **This repository is public.** It names no private plugin, company system or customer.
- **A credential goes only to its own service's host.** `Wire` checks every request and every redirect before signing it.
- **The Postgres plugin only reads.** `Postgres.reading` cannot write, and a statement goes through `Postgres.query`. The one exception is `Postgres.upkeep`, for work that changes no record, such as a vacuum.
- **Every request goes through `Wire`**, which is why the command, scripts and plugins all sign, repeat and log the same way.
- **A command is logged with what it prints.** `runs.recorded` keeps it from `sys.stdout` and `sys.stderr`, so a command prints as usual. `api` and `log` are left out: a request is logged by itself, and its `--header` can hold a secret.
- **The log holds no headers.** A log that cannot be written is a warning, because the request was already sent.
- **Only a request that is safe to repeat is sent again.** A POST or PATCH is repeated only after a 429 or an expired sign-in.
- **`gemma api` keeps `gh api`'s options and meanings.**
- **Answers go to stdout and everything else to stderr.**
- **Whatever can take a while is `timed`**, so it says how long it took and that it is still going.
- **Tests use the stand-in API in `tests/conftest.py`**, never the network or the Azure CLI.
