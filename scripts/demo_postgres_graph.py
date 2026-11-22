"""Rehearse one submission against an explicitly authorized disposable PostgreSQL DB.

Only an isolated, randomly named application schema is created and removed. The
database, server, Azure resources and database roles are never provisioned here.
Extraction and Fabric inputs are the repository's deterministic sample fixtures.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from typing import Any, Callable, Iterator
from uuid import uuid4

from ontology_fusion.archive import LocalArchive
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord
from ontology_fusion.fixtures import FixtureModel, LocalMarkdownParser
from ontology_fusion.ontology import OntologyBundle
from ontology_fusion.pipeline import Pipeline
from ontology_fusion.temporal import PostgreSQLFactStore, Scope


PROJECT = Path(__file__).resolve().parents[1]
VALID_AUGUST = "2026-08-01T00:00:00Z"
KNOWN_BEFORE = "2026-11-10T00:00:00Z"
KNOWN_AFTER = "2026-11-20T00:00:00Z"
LIMIT_PREDICATE = "https://example.org/insurance/EachOccurrenceLimit"


@dataclass(frozen=True)
class SampleRun:
    pipeline: Pipeline
    scope: Scope
    original_run_id: str


@dataclass(frozen=True)
class TestSchema:
    name: str
    connect: Callable[[], Any]
    server_version: str


@contextmanager
def isolated_schema(dsn: str, project: Path = PROJECT) -> Iterator[TestSchema]:
    """Use a disposable schema; never log a DSN or silently use a default DB."""
    import psycopg
    from psycopg import sql

    if not dsn.strip():
        raise ValueError("A disposable PostgreSQL DSN is required")
    schema = "of_graph_test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as admin:
        version = admin.execute("SHOW server_version").fetchone()[0]
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    def connect():
        # The only identifier interpolated into this option is generated above.
        # A fresh, idle connection lets the projector set isolation before SQL.
        return psycopg.connect(dsn, autocommit=False,
                               options=f"-c search_path={schema},pg_catalog")

    try:
        with connect() as connection:
            connection.execute((project / "sql/002_postgresql_canonical_facts.sql").read_text())
            connection.execute((project / "sql/004_postgresql_graph_projection.sql").read_text())
        yield TestSchema(schema, connect, version)
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))


def seed_sample(connect: Callable[[], Any], artifacts: Path,
                project: Path = PROJECT) -> SampleRun:
    """Commit the existing submission and its Fabric corroboration through PG."""
    bundle = OntologyBundle.load(project / "ontology/baseline")
    sample = project / "examples/submission"
    pipeline = Pipeline(
        bundle, LocalArchive(artifacts), PostgreSQLFactStore(connect),
        LocalMarkdownParser(),
        FixtureModel(json.loads((sample / "expected-fields.json").read_text())),
        clock=lambda: "2026-11-01T00:00:00Z",
    )
    principal = demo_principal()
    scope = Scope(principal.tenant_id, "insurance", "submission-001")
    candidate = pipeline.stage(
        principal, "insurance", "submission-001", "submission-001",
        (sample / "submission.md").read_bytes(), "text/markdown",
    )
    pipeline.approve(
        principal, "insurance", "submission-001", candidate["run_id"],
        ReviewRecord(candidate_sha256=candidate["candidate_sha256"], decision="approve",
                     rationale="Synthetic regression approval of the existing sample."),
    )
    structured = pipeline.stage_fabric(
        principal, "insurance", "submission-001",
        json.loads((sample / "fabric-snapshot.json").read_text()),
        json.loads((project / "ontology/baseline/fabric-bindings.json").read_text()),
    )
    pipeline.clock = lambda: "2026-11-02T00:00:00Z"
    pipeline.approve(
        principal, "insurance", "submission-001", structured["run_id"],
        ReviewRecord(candidate_sha256=structured["candidate_sha256"], decision="approve",
                     rationale="Synthetic review confirms the same policy in the Fabric fixture."),
    )
    return SampleRun(pipeline, scope, candidate["run_id"])


def apply_endorsement(sample: SampleRun) -> dict:
    """Use the original document's E-01 quote and normal reviewed correction path."""
    principal = demo_principal()
    correction = sample.pipeline.stage_correction(
        principal, "insurance", "submission-001", sample.original_run_id,
        "eachOccurrenceLimit", "3000000",
        "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01.",
        "2026-07-01T00:00:00Z",
    )
    sample.pipeline.clock = lambda: "2026-11-15T00:00:00Z"
    return sample.pipeline.approve(
        principal, "insurance", "submission-001", correction["run_id"],
        ReviewRecord(candidate_sha256=correction["candidate_sha256"], decision="approve",
                     rationale="Synthetic reviewer verified E-01 in the same submission."),
    )


def run_rehearsal(schema: TestSchema, output: Path) -> dict:
    """Run real PostgreSQL commits/projection reads and retain nonsecret evidence."""
    from rdflib import Dataset
    from ontology_fusion.graph import build_dataset
    from ontology_fusion.postgres_graph import PostgreSQLGraphProjector, StaleProjection
    from ontology_fusion.worker import canonical_nquads

    sample = seed_sample(schema.connect, output / "artifacts")
    projector = PostgreSQLGraphProjector(
        schema.connect, sample.pipeline.bundle,
        authorize_scope=lambda scope: scope == sample.scope,
    )
    before = projector.rebuild(sample.scope)
    apply_endorsement(sample)
    rejected_stale = False
    try:
        projector.snapshot(sample.scope, valid_at=VALID_AUGUST, known_at=KNOWN_AFTER)
    except StaleProjection:
        rejected_stale = True
    if not rejected_stale:
        raise AssertionError("A newly corrected canonical source must invalidate the old projection")
    after = projector.rebuild(sample.scope)
    replay = projector.rebuild(sample.scope)
    if replay["generation_id"] != after["generation_id"] or not replay["replayed"]:
        raise AssertionError("Duplicate rebuild did not reuse the exact generation")

    cases = (
        ("past_knowledge_august_limit", VALID_AUGUST, KNOWN_BEFORE, "2000000"),
        ("current_knowledge_august_limit", VALID_AUGUST, KNOWN_AFTER, "3000000"),
        ("current_knowledge_march_limit", "2026-03-01T00:00:00Z", KNOWN_AFTER, "2000000"),
    )
    checks, snapshots = {}, {}
    for name, valid, known, expected in cases:
        snapshot = projector.snapshot(sample.scope, valid_at=valid, known_at=known)
        actual = [a for a in snapshot["assertions"] if a["predicate_iri"] == LIMIT_PREDICATE]
        if len(actual) != 1 or actual[0]["value"]["value"] != expected:
            raise AssertionError(f"Temporal projection check failed: {name}")
        canonical = sample.pipeline.store.as_of(sample.scope, valid_at=valid, known_at=known)
        if {a["version_id"] for a in snapshot["assertions"]} != {v.version_id for v in canonical}:
            raise AssertionError("Projection assertion IDs disagree with canonical facts")
        checks[name] = actual[0]["value"]["value"]
        snapshots[name] = snapshot
    latest = snapshots["current_knowledge_august_limit"]
    policy = next(a["subject_iri"] for a in latest["assertions"]
                  if a["predicate_iri"] == "https://example.org/insurance/PolicyNumber")
    neighborhood = projector.neighbors(
        sample.scope, start_iri=policy,
        predicates=tuple(r.predicate for r in sample.pipeline.bundle.profile.relationships),
        valid_at=VALID_AUGUST, known_at=KNOWN_AFTER,
    )
    if len(neighborhood["nodes"]) != 3 or len(neighborhood["edges"]) != 2:
        raise AssertionError("Single-sample business neighborhood must contain three entities and two edges")
    versions = sample.pipeline.store.history(sample.scope)
    rdf_bytes = canonical_nquads(build_dataset(sample.scope, versions, sample.pipeline.bundle.graph))
    recovered = Dataset(default_union=False).parse(data=rdf_bytes.decode(), format="nquads")
    if canonical_nquads(recovered) != rdf_bytes:
        raise AssertionError("RDF history did not round-trip without semantic loss")
    (output / "history.nq").write_bytes(rdf_bytes)
    (output / "snapshots.json").write_text(json.dumps(snapshots, indent=2))
    (output / "neighborhood.json").write_text(json.dumps(neighborhood, indent=2))
    return {
        "status": "passed", "sample_count": 1, "scope": asdict(sample.scope),
        "mode": "postgresql_single_submission_regression",
        "server_version": schema.server_version,
        "live_cloud_services_called": False,
        "extraction_mode": "deterministic_existing_sample_fixture",
        "canonical_backend": "PostgreSQL", "canonical_fact_versions": len(versions),
        "projection_before": before, "projection_after": after,
        "stale_projection_rejected": rejected_stale,
        "duplicate_generation_reused": True, "temporal_checks": checks,
        "business_graph": {"nodes": len(neighborhood["nodes"]), "edges": len(neighborhood["edges"])},
        "rdf_history": {"sha256": sha256(rdf_bytes).hexdigest(), "round_trip_verified": True},
        "azure_tenant_validation": "not_run",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acknowledge-test-database", action="store_true",
                        help="Confirm that FUSION_TEST_POSTGRES_DSN names a disposable test database.")
    parser.add_argument("--output", type=Path, default=Path(".local/postgres-graph-demo"))
    args = parser.parse_args()
    if not args.acknowledge_test_database:
        parser.error("Pass --acknowledge-test-database for the isolated-schema rehearsal")
    dsn = os.getenv("FUSION_TEST_POSTGRES_DSN", "")
    if not dsn:
        parser.error("Set FUSION_TEST_POSTGRES_DSN; no default database is used")
    args.output.mkdir(parents=True, exist_ok=True)
    with isolated_schema(dsn) as schema:
        report = run_rehearsal(schema, args.output)
    report["temporary_schema_removed"] = True
    (args.output / "report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
