"""Bounded, parameterized reads from a reviewed Fabric SQL source view.

This reads an existing view; it does not create a warehouse, grant access, or let
the LLM compose SQL. The view must enforce the organization's data permissions.
"""

from __future__ import annotations

import re
import struct
from collections.abc import Callable
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from .http import IntegrationError, TokenProvider

SQL_SCOPE = "https://database.windows.net/.default"
SQL_COPT_SS_ACCESS_TOKEN = 1256
COLUMNS = (
    "tenant_id", "policy_number", "insured_name", "coverage_type", "effective_date",
    "expiry_date", "currency", "each_occurrence_limit", "aggregate_limit",
)
SNAPSHOT_SQL = """SELECT TOP (101)
    [tenant_id], [policy_number], [insured_name], [coverage_type], [effective_date],
    [expiry_date], [currency], [each_occurrence_limit], [aggregate_limit]
FROM [dbo].[ontology_policy_coverage]
WHERE [tenant_id] = ? AND [policy_number] = ?
ORDER BY [coverage_type], [effective_date], [expiry_date]"""


def sql_connection_factory(
    server: str, database: str, token_provider: TokenProvider,
    *, connector: Callable[..., Any] | None = None, read_only: bool = True,
) -> Callable[[], Any]:
    """Entra token refreshed on each new ODBC connection, TLS validation enabled.

    Inject ManagedIdentityCredential through azure_token_provider for hosted
    workloads. A SQL source identity is different from a delegated IQ identity.
    """
    suffixes = (".database.windows.net", ".datawarehouse.fabric.microsoft.com", ".database.fabric.microsoft.com")
    if not re.fullmatch(r"[A-Za-z0-9.-]{3,253}", server) or not server.lower().endswith(suffixes):
        raise ValueError("Configure the supported Azure SQL or Fabric SQL server hostname")
    if not re.fullmatch(r"[A-Za-z0-9 _.-]{1,128}", database):
        raise ValueError("Database name contains unsupported connection-string characters")
    connection_string = (
        f"Driver={{ODBC Driver 18 for SQL Server}};Server=tcp:{server},1433;"
        f"Database={database};Encrypt=yes;TrustServerCertificate=no;"
        + ("ApplicationIntent=ReadOnly;" if read_only else "")
    )

    def connect():
        factory = connector
        if factory is None:
            import pyodbc
            factory = pyodbc.connect
        token = token_provider(SQL_SCOPE)
        if not token:
            raise IntegrationError("SQL access token is unavailable")
        encoded = token.encode("utf-16-le")
        packed = struct.pack("<I", len(encoded)) + encoded
        connection = factory(connection_string, attrs_before={SQL_COPT_SS_ACCESS_TOKEN: packed}, timeout=15, autocommit=False)
        connection.timeout = 30
        return connection

    return connect


def lexical(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise IntegrationError("Fabric source contains a non-finite decimal")
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (str, int, bool)):
        return str(value)
    # Floating point monetary values lose lexical precision: require DECIMAL in
    # the reviewed source view instead of quietly converting a binary float.
    raise IntegrationError("Fabric source value has an unsupported SQL type")


class FabricSQLReader:
    def __init__(self, connection_factory: Callable[[], Any], *, source_id: str = "fabric:sql:dbo.ontology_policy_coverage") -> None:
        self.connect, self.source_id = connection_factory, source_id

    def read_snapshot(
        self, tenant_id: str, policy_number: str, *, knowledge_base: str,
        submission_id: str, captured_at: str | None = None,
    ) -> dict[str, Any]:
        if any(not isinstance(s, str) or not 1 <= len(s) <= 128 for s in (tenant_id, policy_number, knowledge_base, submission_id)):
            raise ValueError("SQL snapshot requires bounded tenant, policy, knowledge-base, and submission identifiers")
        connection = self.connect()
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.execute(SNAPSHOT_SQL, tenant_id, policy_number)
            columns = tuple(str(c[0]).lower() for c in cursor.description)
            if columns != COLUMNS:
                raise IntegrationError("Fabric source view schema differs from its reviewed contract")
            rows = cursor.fetchmany(101)
            if not rows:
                raise IntegrationError("Fabric source contains no matching policy for this tenant")
            if len(rows) > 100:
                raise IntegrationError("Fabric snapshot exceeds 100 rows; narrow the reviewed source view")
            result_rows = []
            for row in rows:
                values = {column: lexical(value) for column, value in zip(COLUMNS, row, strict=True)}
                if values.pop("tenant_id") != tenant_id or values["policy_number"] != policy_number:
                    raise IntegrationError("Fabric returned a row outside the authorized tenant and policy")
                result_rows.append(values)
            # This is a source snapshot, never an approval of canonical facts.
            return {
                "mode": "live_snapshot", "source": self.source_id,
                "tenant_id": tenant_id, "knowledge_base": knowledge_base,
                "submission_id": submission_id,
                "captured_at": captured_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "rows": result_rows,
            }
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()
