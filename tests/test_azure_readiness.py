"""Deployment preflight checks use synthetic releases and a disposable test database."""
import json
import os
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import psycopg
from azure.core.exceptions import ClientAuthenticationError
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
import pytest

from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord
from ontology_fusion.ontology import OntologyBundle, release_bundle
from ontology_fusion.release_integrity import verify_release
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import Scope
from scripts import check_azure_readiness as readiness
from scripts.demo_postgres_graph import isolated_schema


ROOT = Path(__file__).resolve().parents[1]
TENANT = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def release(tmp_path):
    bundle = OntologyBundle.load(ROOT / "ontology/baseline")
    directory = tmp_path / "release"
    release_bundle(bundle, ReviewRecord(candidate_sha256=bundle.sha256, decision="approve",
                   rationale="Reviewed the synthetic test release"), demo_principal().model_copy(
                       update={"tenant_id": TENANT}), "insurance", directory, [])
    return directory


def test_live_composition_uses_horizondb_for_facts_and_projection(monkeypatch, release, tmp_path):
    for key, value in {
        "FUSION_ONTOLOGY_DIR": str(release), "FUSION_DATABASE_TARGET": "horizondb",
        "FUSION_POSTGRES_DSN": "host=fusion.rw.id.eastus.horizondb.azure.com user=fusion_api dbname=fusion sslmode=verify-full",
        "ENTRA_TENANT_ID": TENANT, "ENTRA_API_AUDIENCE": "fixture", "KNOWLEDGE_ACCESS_JSON": "{}",
        "AZURE_STORAGE_ACCOUNT_URL": "https://fixture.blob.core.windows.net", "AZURE_STORAGE_CONTAINER": "fixture",
        "CONTENT_UNDERSTANDING_ENDPOINT": "https://fixture.services.ai.azure.com",
        "AZURE_OPENAI_ENDPOINT": "https://fixture.openai.azure.com", "AZURE_OPENAI_DEPLOYMENT": "fixture",
    }.items():
        monkeypatch.setenv(key, value)
    credential = MagicMock()
    credential.get_token.return_value.token = "fixture-database-token"
    monkeypatch.setattr("ontology_fusion.runtime.azure_credential", lambda: credential)
    driver = MagicMock(side_effect=psycopg.OperationalError("fixture unavailable"))
    monkeypatch.setattr(psycopg, "connect", driver)
    runtime = create_runtime(ROOT, tmp_path, live=True)
    scope = Scope(TENANT, "insurance", "submission-001")
    try:
        for operation in (runtime.pipeline.store.history, runtime.graph_projector(scope).rebuild):
            with pytest.raises(psycopg.OperationalError, match="fixture unavailable"):
                operation(scope)
        assert driver.call_count == 2
        assert all(args.kwargs["password"] == "fixture-database-token" for args in driver.call_args_list)
    finally:
        runtime.pipeline.parser.close()
        runtime.pipeline.model.close()


def test_matching_release_and_scope(release):
    bundle = OntologyBundle.load(release)
    assert verify_release(release, bundle, TENANT, "insurance") == "insurance"
    for tenant, kb in [(TENANT, "other"), ("different-tenant", "insurance")]:
        with pytest.raises(ValueError, match="different tenant or knowledge base"):
            verify_release(release, bundle, tenant, kb)


@pytest.mark.parametrize("artifact", ["manifest.json", "extraction.schema.json", "shapes.ttl"])
def test_release_detects_invalid_approval_or_derived_artifact(release, artifact):
    path = release / artifact
    if artifact == "manifest.json":
        manifest = json.loads(path.read_text())
        manifest["review"]["decision"] = "reject"
        path.write_text(json.dumps(manifest))
    else:
        path.write_text("{}" if artifact.endswith(".json") else "")
    with pytest.raises(ValueError):
        verify_release(release, OntologyBundle.load(release), TENANT)


def test_preflight_reports_separate_issues_without_secrets(monkeypatch, capsys):
    monkeypatch.setenv("FUSION_POSTGRES_DSN", "this-secret-must-stay-private")
    monkeypatch.setenv("AZURE_STORAGE_ACCOUNT_URL", "https://untrusted.invalid/a-private-secret")
    monkeypatch.delenv("FUSION_ONTOLOGY_DIR", raising=False)
    assert readiness.main(["--knowledge-base", "insurance"]) == 1
    output = capsys.readouterr().out
    assert "private" not in output and "secret" not in output
    assert all(json.loads(output)["issues"].values())


def test_preflight_reports_invalid_target(monkeypatch):
    monkeypatch.setenv("FUSION_DATABASE_TARGET", "other-service")
    assert "Set FUSION_DATABASE_TARGET to horizondb or postgres." in readiness.check_settings("insurance")


def test_preflight_redacts_entra_authentication_error(monkeypatch, capsys):
    monkeypatch.setenv("FUSION_POSTGRES_DSN", "fixture")
    connector = MagicMock()
    connector.return_value.side_effect = ClientAuthenticationError("private-provider-diagnostic")
    monkeypatch.setattr(readiness, "database_connector", connector)
    assert readiness.main(["--knowledge-base", "insurance"]) == 1
    output = capsys.readouterr().out
    assert "private-provider-diagnostic" not in output
    assert json.loads(output)["issues"]["postgres"]
    connector.assert_called_once_with("fixture", readiness.azure_credential)


@pytest.mark.parametrize(("target", "server_version", "expected"), [
    ("horizondb", 170009, []),
    ("horizondb", 160014, ["Use PostgreSQL major version 17 for the HorizonDB deployment."]),
    ("horizondb", 180001, ["Use PostgreSQL major version 17 for the HorizonDB deployment."]),
    (None, 150010, []),
    ("postgres", 180001, []),
    ("postgres", 140019, ["Use PostgreSQL 15 or later."]),
])
def test_preflight_server_version(monkeypatch, target, server_version, expected):
    if target is None:
        monkeypatch.delenv("FUSION_DATABASE_TARGET", raising=False)
    else:
        monkeypatch.setenv("FUSION_DATABASE_TARGET", target)
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.info.server_version = server_version
    connection.execute.return_value.fetchone.return_value = (False, False)
    monkeypatch.setattr(readiness, "database_connector", lambda *_: lambda: connection)
    monkeypatch.setattr(readiness, "CANONICAL", {})
    assert readiness.check_database("fixture", graph=False) == expected


@pytest.fixture
def limited_database(monkeypatch, release):
    dsn = os.getenv("FUSION_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set FUSION_TEST_POSTGRES_DSN for the disposable PostgreSQL test")
    with isolated_schema(dsn) as scoped, psycopg.connect(dsn, autocommit=True) as admin:
        role = sql.Identifier("of_preflight_" + uuid4().hex)
        schema = sql.Identifier(scoped.name)
        if not admin.execute("SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname=current_user").fetchone()[0]:
            pytest.skip("The disposable test requires CREATEROLE")
        admin.execute(sql.SQL("CREATE ROLE {}").format(role))
        try:
            admin.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, role))
            limited_dsn = make_conninfo(dsn, options=f"-c role={role.as_string()[1:-1]} -c search_path={scoped.name},pg_catalog")
            for key, value in {
                "FUSION_POSTGRES_DSN": limited_dsn, "FUSION_ONTOLOGY_DIR": str(release),
                "FUSION_DATABASE_TARGET": "postgres",
                "ENTRA_TENANT_ID": TENANT, "ENTRA_API_AUDIENCE": "fixture-audience",
                "KNOWLEDGE_ACCESS_JSON": '{"fixture-user":["insurance"]}',
                "AZURE_STORAGE_ACCOUNT_URL": "https://fixture.blob.core.windows.net",
                "AZURE_STORAGE_CONTAINER": "fixture", "AZURE_OPENAI_DEPLOYMENT": "fixture",
                "AZURE_OPENAI_ENDPOINT": "https://fixture.openai.azure.com",
                "CONTENT_UNDERSTANDING_ENDPOINT": "https://fixture.services.ai.azure.com",
            }.items():
                monkeypatch.setenv(key, value)
            yield admin, schema, role, limited_dsn
        finally:
            admin.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(schema, role))
            admin.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(schema, role))
            admin.execute(sql.SQL("DROP ROLE {}").format(role))


@pytest.mark.postgres
def test_preflight_with_real_limited_runtime_role(limited_database, capsys):
    admin, schema, role, limited_dsn = limited_database
    admin.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(schema, role))
    for table, privileges in readiness.CANONICAL.items():
        admin.execute(sql.SQL("GRANT {} ON {}.{} TO {}").format(
            sql.SQL(",").join(map(sql.SQL, privileges)), schema, sql.Identifier(table), role))
    assert readiness.main(["--knowledge-base", "insurance", "--graph"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "passed"
    options = conninfo_to_dict(limited_dsn)["options"]
    read_only_dsn = make_conninfo(limited_dsn, options=f"{options} -c default_transaction_read_only=on")
    assert readiness.check_database(read_only_dsn, graph=True) == [
        "Use the writable database endpoint and a runtime session that allows writes."
    ]
    admin.execute(sql.SQL("REVOKE UPDATE ON {}.of_slots FROM {}").format(schema, role))
    admin.execute(sql.SQL("ALTER TABLE {}.of_graph_nodes DISABLE ROW LEVEL SECURITY").format(schema))
    admin.execute(sql.SQL("ALTER TABLE {}.of_graph_nodes RENAME COLUMN iri TO obsolete_iri").format(schema))
    issues = readiness.check_database(limited_dsn, graph=True)
    assert any("UPDATE on of_slots" in issue for issue in issues)
    assert any("row-level security on of_graph_nodes" in issue for issue in issues)
    assert any("columns on of_graph_nodes: iri" in issue for issue in issues)


def test_preflight_graph_modes_are_mutually_exclusive(capsys):
    with pytest.raises(SystemExit) as exit_info:
        readiness.main(["--knowledge-base", "insurance", "--graph", "--graph-writer"])
    assert exit_info.value.code == 2
    assert "--graph-writer: not allowed with argument --graph" in capsys.readouterr().err


@pytest.mark.postgres
def test_preflight_with_real_projection_worker_role(limited_database, capsys):
    admin, schema, role, _ = limited_database
    admin.execute(sql.SQL("GRANT SELECT ON {}.of_slots, {}.of_versions TO {}").format(schema, schema, role))
    graph_tables = sql.SQL(", ").join(sql.SQL("{}.{}").format(schema, sql.Identifier(table)) for table in (
        "of_graph_generations", "of_graph_nodes", "of_graph_assertions", "of_graph_active",
    ))
    admin.execute(sql.SQL("GRANT SELECT, INSERT ON {} TO {}").format(graph_tables, role))
    admin.execute(sql.SQL("GRANT UPDATE ON {}.of_graph_active TO {}").format(schema, role))
    command = ["--knowledge-base", "insurance", "--graph-writer"]
    assert readiness.main(command) == 0
    assert json.loads(capsys.readouterr().out)["issues"]["postgres"] == []

    admin.execute(sql.SQL("REVOKE UPDATE ON {}.of_graph_active FROM {}").format(schema, role))
    admin.execute(sql.SQL("REVOKE INSERT ON {}.of_graph_assertions FROM {}").format(schema, role))
    admin.execute(sql.SQL("ALTER TABLE {}.of_graph_nodes NO FORCE ROW LEVEL SECURITY").format(schema))
    assert readiness.main(command) == 1
    issues = json.loads(capsys.readouterr().out)["issues"]["postgres"]
    assert len(issues) == 3
    assert any("UPDATE on of_graph_active" in issue for issue in issues)
    assert any("INSERT on of_graph_assertions" in issue for issue in issues)
    assert any("row-level security on of_graph_nodes" in issue for issue in issues)
