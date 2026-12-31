"""Shared domain-specific I/O and SDK exception tuples.

Centralizes narrow, explicit exception boundaries so callers in ``routes``,
``services``, ``retrieval``, ``ingestion``, and ``mcp_server`` catch real
transport/database/serialization failures without masking programming bugs
(``AttributeError``, ``TypeError``, ``KeyError``).
"""

from __future__ import annotations

import json

import httpx
import psycopg
from neo4j.exceptions import DriverError, Neo4jError
from qdrant_client.http.exceptions import ApiException as QdrantApiException
from qdrant_client.http.exceptions import UnexpectedResponse as QdrantUnexpectedResponse

# Database and cache I/O boundaries
NEO4J_ERRORS: tuple[type[BaseException], ...] = (
    DriverError,
    Neo4jError,
    OSError,
    TimeoutError,
)
POSTGRES_ERRORS: tuple[type[BaseException], ...] = (
    psycopg.Error,
    OSError,
    TimeoutError,
)
QDRANT_ERRORS: tuple[type[BaseException], ...] = (
    QdrantApiException,
    QdrantUnexpectedResponse,
    OSError,
    TimeoutError,
)
STORAGE_IO_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    TimeoutError,
    RuntimeError,
)

# Outbound HTTP and serialization boundaries
HTTP_ERRORS: tuple[type[BaseException], ...] = (
    httpx.HTTPError,
    OSError,
    TimeoutError,
)
PARSE_ERRORS: tuple[type[BaseException], ...] = (
    ValueError,
    json.JSONDecodeError,
)

# Combined route/tool external-service boundary (no KeyError/TypeError/AttributeError)
SERVICE_BOUNDARY_ERRORS: tuple[type[BaseException], ...] = (
    httpx.HTTPError,
    DriverError,
    Neo4jError,
    psycopg.Error,
    QdrantApiException,
    QdrantUnexpectedResponse,
    OSError,
    TimeoutError,
    RuntimeError,
    ValueError,
)
