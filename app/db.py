"""Shared connections for the API: Postgres (read-only for tools, writer for audit) and Elasticsearch."""
from functools import lru_cache

import psycopg
from elasticsearch import Elasticsearch

import config


def pg_ro() -> psycopg.Connection:
    """copilot_ro: SELECT on gold + ref only. Every agent tool uses this."""
    return psycopg.connect(host=config.PG_HOST, port=config.PG_INTERNAL_PORT, dbname=config.WAREHOUSE_DB,
                           user=config.COPILOT_PG_USER, password=config.COPILOT_PG_PASSWORD, autocommit=True)


def pg_writer() -> psycopg.Connection:
    """Writer: audit tables and feedback only. Never handed to the model."""
    return psycopg.connect(host=config.PG_HOST, port=config.PG_INTERNAL_PORT, dbname=config.WAREHOUSE_DB,
                           user=config.WAREHOUSE_USER, password=config.WAREHOUSE_PASSWORD, autocommit=True)


@lru_cache
def es() -> Elasticsearch:
    return Elasticsearch(config.ES_URL, request_timeout=10)
