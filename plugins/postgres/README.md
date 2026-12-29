# Postgres for Gemma

```bash
gemma postgres query things 'SELECT count(*) FROM orders'   # one read-only statement, or @file
gemma postgres check things                                 # what is stale, wasted, missing or about to run out
gemma postgres vacuum things --apply                        # tidy every table after a restore
```

## Add a database

This plugin knows no database. A package of yours describes one:

```python
from gemma_azure import AzureCli, azure_user
from gemma_postgres import Postgres

things = Postgres(
    host="things.postgres.database.azure.com",
    database="things",
    user=azure_user,
    password=AzureCli(tenant="...", scope="https://ossrdbms-aad.database.windows.net/.default"),
)
```

```toml
[project.entry-points."gemma_postgres.databases"]
things = "things_plugin:things"
```

`user` is a name or a function that returns one. `password` is a function, called for each connection. `owner` names the role that owns the tables, if `vacuum` has to act as one. The server's certificate is checked against those the computer trusts.

Gemma's log keeps each statement and the rows it returned.
