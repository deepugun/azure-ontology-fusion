"""Deployment preflight checks use synthetic releases and a disposable test database."""
import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord
from ontology_fusion.ontology import OntologyBundle, release_bundle
from ontology_fusion.release_integrity import verify_release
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


@pytest.mark.postgres
def test_preflight_with_real_limited_runtime_role(monkeypatch, release, capsys):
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
            admin.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(schema, role))
            for table, privileges in readiness.CANONICAL.items():
                admin.execute(sql.SQL("GRANT {} ON {}.{} TO {}").format(
                    sql.SQL(",").join(map(sql.SQL, privileges)), schema, sql.Identifier(table), role))
            limited_dsn = make_conninfo(dsn, options=f"-c role={role.as_string()[1:-1]} -c search_path={scoped.name},pg_catalog")
            for key, value in {
                "FUSION_POSTGRES_DSN": limited_dsn, "FUSION_ONTOLOGY_DIR": str(release),
                "ENTRA_TENANT_ID": TENANT, "ENTRA_API_AUDIENCE": "fixture-audience",
                "KNOWLEDGE_ACCESS_JSON": '{"fixture-user":["insurance"]}',
                "AZURE_STORAGE_ACCOUNT_URL": "https://fixture.blob.core.windows.net",
                "AZURE_STORAGE_CONTAINER": "fixture", "AZURE_OPENAI_DEPLOYMENT": "fixture",
                "AZURE_OPENAI_ENDPOINT": "https://fixture.openai.azure.com",
                "CONTENT_UNDERSTANDING_ENDPOINT": "https://fixture.services.ai.azure.com",
            }.items():
                monkeypatch.setenv(key, value)
            assert readiness.main(["--knowledge-base", "insurance", "--graph"]) == 0
            assert json.loads(capsys.readouterr().out)["status"] == "passed"
            admin.execute(sql.SQL("REVOKE UPDATE ON {}.of_slots FROM {}").format(schema, role))
            admin.execute(sql.SQL("ALTER TABLE {}.of_graph_nodes DISABLE ROW LEVEL SECURITY").format(schema))
            admin.execute(sql.SQL("ALTER TABLE {}.of_graph_nodes RENAME COLUMN iri TO obsolete_iri").format(schema))
            issues = readiness.check_database(limited_dsn, graph=True)
            assert any("UPDATE on of_slots" in issue for issue in issues)
            assert any("row-level security on of_graph_nodes" in issue for issue in issues)
            assert any("columns on of_graph_nodes: iri" in issue for issue in issues)
        finally:
            admin.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(schema, role))
            admin.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(schema, role))
            admin.execute(sql.SQL("DROP ROLE {}").format(role))
