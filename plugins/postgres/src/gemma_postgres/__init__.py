"""Postgres databases for Gemma: read-only queries, a health check and a vacuum."""

from gemma import Plugin
from gemma_postgres.cli import app
from gemma_postgres.database import Postgres

__all__ = ["Postgres", "plugin"]

plugin = Plugin(commands={"postgres": app})
