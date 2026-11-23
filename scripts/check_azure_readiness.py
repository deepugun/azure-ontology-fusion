"""Check live settings, release integrity and database grants using the configured runtime identity."""
import argparse
import json
import os
from pathlib import Path
import re
from uuid import UUID

import psycopg
from azure.core.exceptions import AzureError

from ontology_fusion.auth import verifier_from_env
from ontology_fusion.contracts import identifier
from ontology_fusion.horizondb import database_connector, database_target
from ontology_fusion.integrations.http import validate_endpoint
from ontology_fusion.ontology import OntologyBundle
from ontology_fusion.release_integrity import verify_release
from ontology_fusion.runtime import azure_credential


REQUIRED = ("ENTRA_TENANT_ID", "ENTRA_API_AUDIENCE", "KNOWLEDGE_ACCESS_JSON", "FUSION_ONTOLOGY_DIR",
            "CONTENT_UNDERSTANDING_ENDPOINT", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT",
            "AZURE_STORAGE_ACCOUNT_URL", "AZURE_STORAGE_CONTAINER", "FUSION_POSTGRES_DSN")
ENDPOINTS = {
    "AZURE_STORAGE_ACCOUNT_URL": (".blob.core.windows.net",),
    "CONTENT_UNDERSTANDING_ENDPOINT": (".cognitiveservices.azure.com", ".services.ai.azure.com"),
    "AZURE_OPENAI_ENDPOINT": (".openai.azure.com", ".services.ai.azure.com"),
}
# The API writes canonical facts. A standalone projection worker only reads
# slots and versions, inserts the derived graph and updates its active pointer.
CANONICAL = {"of_slots": ("SELECT", "INSERT", "UPDATE"), "of_versions": ("SELECT", "INSERT", "UPDATE"),
             "of_commands": ("SELECT", "INSERT"), "of_outbox": ("SELECT", "INSERT", "UPDATE")}
GRAPH = ("of_graph_generations", "of_graph_active", "of_graph_nodes", "of_graph_assertions")
GRAPH_WRITER = {
    "of_slots": ("SELECT",),
    "of_versions": ("SELECT",),
    **dict.fromkeys(GRAPH, ("SELECT", "INSERT")),
    "of_graph_active": ("SELECT", "INSERT", "UPDATE"),
}
COLUMNS = {
    "of_slots": "scope_key slot_key tenant_id knowledge_base_id submission_id slot_json revision latest_recorded",
    "of_versions": "version_id scope_key slot_key value_json valid_from valid_to recorded_from recorded_to "
                   "evidence_json ontology_version revision derived_from",
    "of_commands": "scope_key command_id payload_hash result_json",
    "of_outbox": "event_id scope_key payload_json created_at delivered_at",
    "of_graph_generations": "scope_key generation_id canonical_sha256 ontology_sha256 projector_version "
                            "source_fact_versions source_slot_revisions created_at",
    "of_graph_active": "scope_key generation_id activated_at",
    "of_graph_nodes": "scope_key generation_id iri kind",
    "of_graph_assertions": "scope_key generation_id version_id assertion_id slot_key subject_iri predicate_iri "
                           "object_iri kind value_json qualifiers_json literal_lexical literal_datatype "
                           "literal_language valid_from valid_to recorded_from recorded_to evidence_json "
                           "ontology_version revision derived_from",
}


def check_settings(knowledge_base: str) -> list[str]:
    issues = [f"Set {name}." for name in REQUIRED if not os.getenv(name, "").strip()]
    for name, allowed in ENDPOINTS.items():
        if os.getenv(name):
            try:
                validate_endpoint(os.environ[name], allowed)
            except ValueError:
                issues.append(f"Configure {name} with the service HTTPS origin.")
    try:
        if UUID(os.environ["ENTRA_TENANT_ID"]).int == 0:
            raise ValueError
        grants = verifier_from_env().grants
        if (not isinstance(grants, dict) or not all(isinstance(value, list) and
                all(isinstance(kb, str) for kb in value) for value in grants.values())
                or not any(knowledge_base in value for value in grants.values())):
            raise ValueError
    except PermissionError:
        issues.append("Mount a readable and valid FUSION_DOCUMENT_ACCESS_FILE.")
    except (ValueError, KeyError, TypeError):
        issues.append("Check the Entra tenant UUID, API audience and knowledge-base grants.")
    if os.getenv("FUSION_CREDENTIAL_MODE", "managed") not in {"managed", "developer"}:
        issues.append("Set FUSION_CREDENTIAL_MODE to managed or developer.")
    if os.getenv("FUSION_CANONICAL_BACKEND", "postgres") != "postgres":
        issues.append("Set FUSION_CANONICAL_BACKEND to postgres.")
    try:
        database_target()
    except ValueError:
        issues.append("Set FUSION_DATABASE_TARGET to horizondb or postgres.")
    if os.getenv("FUSION_RECOVERY_PASSES", "0") not in {"0", "1", "2", "3"}:
        issues.append("Set FUSION_RECOVERY_PASSES to an integer from 0 to 3.")
    if os.getenv("ONELAKE_WORKSPACE_ID") and not os.getenv("ONELAKE_LAKEHOUSE_ID"):
        issues.append("Set ONELAKE_LAKEHOUSE_ID for the configured OneLake workspace.")
    container = os.getenv("AZURE_STORAGE_CONTAINER")
    if container and not re.fullmatch(r"(?!.*--)[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", container):
        issues.append("Set AZURE_STORAGE_CONTAINER to a valid Blob container name.")
    if len(os.getenv("AZURE_OPENAI_DEPLOYMENT", "")) > 128:
        issues.append("Set AZURE_OPENAI_DEPLOYMENT to a deployment name of at most 128 characters.")
    return issues


def check_database(dsn: str, graph: bool = False, *, graph_writer: bool = False) -> list[str]:
    issues = []
    if graph_writer:
        privileges = GRAPH_WRITER
    elif graph:
        privileges = {**CANONICAL, **dict.fromkeys(GRAPH, ("SELECT",))}
    else:
        privileges = CANONICAL
    connect = database_connector(dsn, azure_credential)
    with connect() as connection:
        # Observe the connection's effective mode before setting our own catalog transaction read-only.
        connection.execute("SET LOCAL statement_timeout = '10s'")
        recovering, read_only = connection.execute("""
            SELECT pg_is_in_recovery(), current_setting('transaction_read_only')::boolean
        """).fetchone()
        connection.rollback()
        if recovering or read_only:
            issues.append("Use the writable database endpoint and a runtime session that allows writes.")
        connection.execute("SET TRANSACTION READ ONLY")
        connection.execute("SET LOCAL statement_timeout = '10s'")
        major = connection.info.server_version // 10000
        if database_target() == "horizondb" and major != 17:
            issues.append("Use PostgreSQL major version 17 for the HorizonDB deployment.")
        elif major < 15:
            issues.append("Use PostgreSQL 15 or later.")
        for table, permissions in privileges.items():
            row = connection.execute("""
                SELECT c.oid, c.relkind, pg_has_role(c.relowner, 'USAGE'),
                       has_table_privilege(c.oid, 'TRUNCATE'), c.relforcerowsecurity AND row_security_active(c.oid),
                       EXISTS (SELECT FROM pg_policy WHERE polrelid = c.oid AND polname = 'of_graph_scope'),
                       ARRAY(SELECT attname::text FROM pg_attribute
                             WHERE attrelid = c.oid AND attnum > 0 AND NOT attisdropped)
                FROM pg_class c WHERE c.oid = to_regclass(%s)
            """, (table,)).fetchone()
            if row is None or row[1] != "r":
                issues.append(f"Apply the application migration and check the search path for {table}.")
                continue
            oid, _, owner, truncate, rls_active, graph_policy, columns = row
            missing_columns = set(COLUMNS[table].split()) - set(columns)
            if missing_columns:
                issues.append(f"Restore required columns on {table}: {', '.join(sorted(missing_columns))}.")
            if owner or truncate:
                issues.append(f"Use a nonowner runtime role without TRUNCATE on {table}.")
            missing = connection.execute("""
                SELECT privilege FROM unnest(%s::text[]) AS privilege
                WHERE NOT has_table_privilege(%s::oid, privilege)
            """, (list(permissions), oid)).fetchall()
            if missing:
                issues.append(f"Grant {', '.join(p[0] for p in missing)} on {table} to the runtime role.")
            if table in GRAPH and not (rls_active and graph_policy):
                issues.append(f"Verify graph scope policy and forced, effective row-level security on {table}.")
    return issues


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--knowledge-base", required=True, type=identifier)
    graph_mode = parser.add_mutually_exclusive_group()
    graph_mode.add_argument("--graph", action="store_true", help="Check API grants plus graph SELECT and RLS")
    graph_mode.add_argument("--graph-writer", action="store_true",
                           help="Check projection worker grants: read slots and versions, read and insert graph rows, "
                                "update the active generation, and enforce graph RLS")
    args = parser.parse_args(argv)
    checks = {"configuration": check_settings(args.knowledge_base)}
    try:
        directory = Path(os.environ["FUSION_ONTOLOGY_DIR"])
        bundle = OntologyBundle.load(directory)
        verify_release(directory, bundle, os.environ["ENTRA_TENANT_ID"], args.knowledge_base)
        checks["release"] = []
    except Exception:
        # Parser and SDK diagnostics can contain ontology contents, paths and DSNs.
        checks["release"] = ["Mount the complete reviewed release for this tenant and KB. Check the manifest, profile, RDF, SHACL and schema."]
    try:
        checks["postgres"] = check_database(os.environ["FUSION_POSTGRES_DSN"], args.graph, graph_writer=args.graph_writer)
    except (psycopg.Error, AzureError, KeyError, ValueError):
        checks["postgres"] = ["Check the database target, writable endpoint, TLS, credentials and runtime role access."]
    passed = not any(checks.values())
    print(json.dumps({"status": "passed" if passed else "failed", "issues": checks}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
