"""PostgreSQL connections for Azure HorizonDB and existing PostgreSQL deployments."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import TYPE_CHECKING

import psycopg
from psycopg.conninfo import conninfo_to_dict

if TYPE_CHECKING:
    from azure.core.credentials import TokenCredential

# The Azure public-cloud PostgreSQL audience is shared by HorizonDB.
DATABASE_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"


def database_target() -> str:
    # Existing installations without this setting retain their original DSN semantics.
    target = os.getenv("FUSION_DATABASE_TARGET", "postgres")
    if target not in {"horizondb", "postgres"}:
        raise ValueError("Set FUSION_DATABASE_TARGET to horizondb or postgres.")
    return target


def database_connector(dsn: str, credential_factory: Callable[[], TokenCredential]) -> Callable[[], psycopg.Connection]:
    """Build the factory shared by the API, MCP, worker and deployment preflight."""
    if database_target() == "postgres":
        return lambda: psycopg.connect(dsn, autocommit=False, connect_timeout=10)

    try:
        params = conninfo_to_dict(dsn)
    except psycopg.Error:
        # libpq diagnostics for malformed DSNs can include their contents.
        raise ValueError("Invalid HorizonDB connection string.") from None

    allowed = {"host", "port", "dbname", "user", "application_name", "sslmode", "sslrootcert"}
    if params.keys() - allowed:
        raise ValueError("Use a passwordless HorizonDB DSN with host, port, dbname, user and TLS settings.")
    host = params.get("host", "")
    # An empty reader pool can route its read-only endpoint to the writer until a replica is added.
    if not re.fullmatch(r"[a-z0-9-]+\.rw\.[a-z0-9-]+\.[a-z0-9-]+\.horizondb\.azure\.com", host, re.IGNORECASE):
        raise ValueError("Use the Azure HorizonDB primary endpoint hostname from the Azure portal.")
    if not params.get("user") or not params.get("dbname"):
        raise ValueError("Specify the mapped Entra database role and database name.")
    if params.get("sslmode") != "verify-full":
        raise ValueError("Set sslmode=verify-full for Azure HorizonDB.")

    credential = credential_factory()

    def connect() -> psycopg.Connection:
        # Azure Identity caches and renews tokens. Request one at every physical connection.
        password = credential.get_token(DATABASE_SCOPE).token
        if not password:
            raise ValueError("Could not obtain a HorizonDB access token.")
        return psycopg.connect(
            **params, password=password, autocommit=False, connect_timeout=10,
            target_session_attrs="read-write", gssencmode="disable", ssl_min_protocol_version="TLSv1.2",
        )

    return connect
