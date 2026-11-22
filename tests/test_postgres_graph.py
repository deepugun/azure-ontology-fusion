"""Opt-in PostgreSQL integration tests; every business fact uses the one sample.

Set FUSION_TEST_POSTGRES_DSN to a disposable database where temporary schemas
may be created. No Azure service is contacted. Missing DB access is a skip,
never a substitute passing mock result.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import importlib.util
import os
from pathlib import Path
import sys
from threading import Event
import time
from uuid import uuid4

import pytest
from rdflib import RDF, XSD

from ontology_fusion.ontology import OntologyBundle
from ontology_fusion.temporal import FactInput, FactSlot, Scope


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("postgres_graph_demo", ROOT / "scripts/demo_postgres_graph.py")
demo = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = demo
spec.loader.exec_module(demo)
pytestmark = pytest.mark.postgres


@pytest.fixture
def pg_schema():
    dsn = os.getenv("FUSION_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set FUSION_TEST_POSTGRES_DSN to an explicitly disposable PostgreSQL database")
    pytest.importorskip("psycopg")
    with demo.isolated_schema(dsn) as schema:
        yield schema


@pytest.fixture
def sample(pg_schema, tmp_path):
    return demo.seed_sample(pg_schema.connect, tmp_path / "artifacts")


@pytest.fixture
def projector(pg_schema, sample):
    from ontology_fusion.postgres_graph import PostgreSQLGraphProjector
    return PostgreSQLGraphProjector(pg_schema.connect, sample.pipeline.bundle,
                                    authorize_scope=lambda scope: scope == sample.scope)


def limit_assertion(snapshot):
    result = [a for a in snapshot["assertions"] if a["predicate_iri"] == demo.LIMIT_PREDICATE]
    assert len(result) == 1
    return result[0]


def current(projector, scope, **kwargs):
    return projector.snapshot(scope, valid_at=demo.VALID_AUGUST,
                              known_at=demo.KNOWN_AFTER, **kwargs)


def test_temporal_correction_preserves_canonical_traceability(projector, sample):
    from ontology_fusion.postgres_graph import StaleProjection
    first = projector.rebuild(sample.scope)
    old = limit_assertion(current(projector, sample.scope))
    assert old["value"]["value"] == "2000000"
    assert old["recorded_to"] is None
    assert old["qualifiers"] == {"basis": "each-occurrence", "currency": "USD"}
    assert old["literal_datatype"] == str(XSD.decimal)
    assert {e["source_kind"] for e in old["evidence"]} == {"document", "fabric"}

    demo.apply_endorsement(sample)
    with pytest.raises(StaleProjection):
        current(projector, sample.scope)
    stale = current(projector, sample.scope, allow_stale=True)
    assert stale["stale"] is True
    assert stale["generation_id"] == first["generation_id"]
    new = projector.rebuild(sample.scope)
    assert new["generation_id"] != first["generation_id"]
    assert new["canonical_sha256"] != first["canonical_sha256"]

    after = current(projector, sample.scope)
    assert after["stale"] is False
    assert limit_assertion(after)["value"]["value"] == "3000000"
    before = projector.snapshot(sample.scope, valid_at=demo.VALID_AUGUST,
                                known_at=demo.KNOWN_BEFORE)
    assert limit_assertion(before)["value"]["value"] == "2000000"
    assert limit_assertion(before)["version_id"] == old["version_id"]
    assert limit_assertion(before)["recorded_to"].startswith("2026-11-15")
    canonical = sample.pipeline.store.as_of(sample.scope, valid_at=demo.VALID_AUGUST,
                                            known_at=demo.KNOWN_AFTER)
    assert {a["version_id"] for a in after["assertions"]} == {v.version_id for v in canonical}
    for assertion in after["assertions"]:
        fact = next(v for v in canonical if v.version_id == assertion["version_id"])
        assert assertion["slot_key"] == fact.slot.key
        assert assertion["ontology_version"] == fact.ontology_version
        assert assertion["subject_iri"] == fact.slot.subject
        assert assertion["assertion_id"].endswith(fact.version_id)


@pytest.mark.parametrize(("valid", "known", "expected"), [
    ("2026-06-30T23:59:59.999999Z", "2026-11-15T00:00:00Z", "2000000"),
    ("2026-07-01T00:00:00Z", "2026-11-15T00:00:00Z", "3000000"),
    ("2026-07-01T00:00:00Z", "2026-11-14T23:59:59.999999Z", "2000000"),
])
def test_both_time_axes_have_half_open_boundaries(projector, sample, valid, known, expected):
    demo.apply_endorsement(sample)
    projector.rebuild(sample.scope)
    result = projector.snapshot(sample.scope, valid_at=valid, known_at=known)
    assert limit_assertion(result)["value"]["value"] == expected
    assert projector.snapshot(sample.scope, valid_at="2027-01-01T00:00:00Z",
                              known_at=known)["assertions"] == []


def test_duplicate_and_concurrent_rebuilds_converge(pg_schema, projector, sample):
    first = projector.rebuild(sample.scope)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: projector.rebuild(sample.scope), range(2)))
    assert all(r["generation_id"] == first["generation_id"] for r in results)
    assert all(r["replayed"] for r in results)
    with pg_schema.connect() as connection:
        connection.execute("SELECT set_config('app.scope_key', %s, true)", (sample.scope.key,))
        assert connection.execute("SELECT count(*) FROM of_graph_generations").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM of_graph_assertions").fetchone()[0] == len(
            sample.pipeline.store.history(sample.scope))


def test_generation_is_independent_of_physical_database_row_order(pg_schema, projector, sample):
    first = projector.rebuild(sample.scope)
    snapshot_before = current(projector, sample.scope)
    with pg_schema.connect() as connection:
        before_order = connection.execute(
            "SELECT version_id FROM of_versions ORDER BY ctid").fetchall()
        # Re-write the identical payloads in a deliberately different physical
        # order. A source digest must depend on canonical content, never heap order.
        for version_id, in reversed(before_order):
            connection.execute("UPDATE of_versions SET value_json=value_json WHERE version_id=%s",
                               (version_id,))
        after_order = connection.execute(
            "SELECT version_id FROM of_versions ORDER BY ctid").fetchall()
        assert after_order != before_order
    after = projector.rebuild(sample.scope)
    assert after["generation_id"] == first["generation_id"]
    assert after["canonical_sha256"] == first["canonical_sha256"]
    assert after["replayed"] is True
    assert current(projector, sample.scope)["assertions"] == snapshot_before["assertions"]


def test_identical_rdf_triples_keep_distinct_qualified_assertions(projector, sample):
    """A technical qualifier variant must retain its assertion beside the RDF triple."""
    original = next(v for v in sample.pipeline.store.as_of(
        sample.scope, valid_at=demo.VALID_AUGUST, known_at=demo.KNOWN_AFTER)
        if v.slot.predicate == demo.LIMIT_PREDICATE)
    # This deliberately introduced qualifier is a representation regression,
    # not a second document or a claim that the extraction profile produces it.
    qualified = FactSlot(original.slot.subject, original.slot.predicate,
                         {**original.slot.qualifiers, "test-context": "second-qualified-claim"})
    sample.pipeline.store.commit(
        sample.scope,
        FactInput(qualified, original.value, original.valid_from, original.valid_to,
                  original.evidence, original.ontology_version),
        recorded_at="2026-11-03T00:00:00Z", command_id="qualified-assertion-regression", expected_revision=0,
    )
    projector.rebuild(sample.scope)
    assertions = [a for a in current(projector, sample.scope)["assertions"]
                  if a["predicate_iri"] == demo.LIMIT_PREDICATE]
    assert len(assertions) == 2
    assert len({a["assertion_id"] for a in assertions}) == 2
    assert len({a["slot_key"] for a in assertions}) == 2
    assert len({(a["subject_iri"], a["predicate_iri"], a["literal_lexical"], a["literal_datatype"])
                for a in assertions}) == 1


def test_failed_rebuild_keeps_previous_active_generation(pg_schema, projector, sample):
    from ontology_fusion.postgres_graph import PostgreSQLGraphProjector, StaleProjection
    first = projector.rebuild(sample.scope)
    demo.apply_endorsement(sample)

    class FailingCursor:
        def __init__(self, cursor):
            self.cursor = cursor

        def execute(self, statement, params=None):
            if "INSERT INTO of_graph_assertions" in str(statement):
                raise RuntimeError("injected projection insert failure")
            self.cursor.execute(statement, params)
            return self

        def executemany(self, statement, params):
            if "INSERT INTO of_graph_assertions" in str(statement):
                raise RuntimeError("injected projection insert failure")
            return self.cursor.executemany(statement, params)

        def __getattr__(self, name):
            return getattr(self.cursor, name)

    class FailingConnection:
        def __init__(self):
            self.connection = pg_schema.connect()

        def cursor(self, *args, **kwargs):
            return FailingCursor(self.connection.cursor(*args, **kwargs))

        def __getattr__(self, name):
            return getattr(self.connection, name)

    broken = PostgreSQLGraphProjector(FailingConnection, sample.pipeline.bundle,
                                      authorize_scope=lambda scope: scope == sample.scope)
    with pytest.raises(RuntimeError, match="injected projection insert failure"):
        broken.rebuild(sample.scope)
    with pg_schema.connect() as connection:
        connection.execute("SELECT set_config('app.scope_key', %s, true)", (sample.scope.key,))
        assert connection.execute("SELECT generation_id FROM of_graph_active").fetchone()[0] == first["generation_id"]
        assert connection.execute("SELECT count(*) FROM of_graph_generations").fetchone()[0] == 1
    with pytest.raises(StaleProjection):
        current(projector, sample.scope)
    assert projector.rebuild(sample.scope)["generation_id"] != first["generation_id"]
    assert limit_assertion(current(projector, sample.scope))["value"]["value"] == "3000000"


def test_incomplete_cached_generation_fails_reads_and_replay(pg_schema, projector, sample):
    from ontology_fusion.postgres_graph import ProjectionIntegrityError
    first = projector.rebuild(sample.scope)
    with pg_schema.connect() as connection:
        connection.execute("SELECT set_config('app.scope_key', %s, true)", (sample.scope.key,))
        leaf = connection.execute("""SELECT a.version_id FROM of_graph_assertions a
            WHERE a.scope_key=%s AND a.generation_id=%s
              AND NOT EXISTS (SELECT 1 FROM of_graph_assertions child
                WHERE child.scope_key=a.scope_key AND child.generation_id=a.generation_id
                  AND child.derived_from=a.version_id)
            ORDER BY a.version_id LIMIT 1""", (sample.scope.key, first["generation_id"])).fetchone()[0]
        # Test-only administrative corruption; the application writer is not
        # granted DELETE on immutable generation content.
        connection.execute("""DELETE FROM of_graph_assertions
            WHERE scope_key=%s AND generation_id=%s AND version_id=%s""",
                           (sample.scope.key, first["generation_id"], leaf))
    for allow_stale in (False, True):
        with pytest.raises(ProjectionIntegrityError, match="incomplete"):
            current(projector, sample.scope, allow_stale=allow_stale)
    with pytest.raises(ProjectionIntegrityError, match="incomplete"):
        projector.rebuild(sample.scope)
    with pg_schema.connect() as connection:
        connection.execute("SELECT set_config('app.scope_key', %s, true)", (sample.scope.key,))
        assert connection.execute("SELECT generation_id FROM of_graph_active").fetchone()[0] == first["generation_id"]
        assert connection.execute("SELECT count(*) FROM of_graph_generations").fetchone()[0] == 1
    assert len(sample.pipeline.store.history(sample.scope)) == first["source_fact_versions"]


@pytest.mark.parametrize("mutation", ["rdf", "profile"])
def test_constructor_rejects_bundle_mutated_after_digest(mutation):
    from rdflib import Literal, RDFS, URIRef
    from ontology_fusion.postgres_graph import PostgreSQLGraphProjector
    bundle = OntologyBundle.load(ROOT / "ontology/baseline")
    if mutation == "rdf":
        bundle.graph.add((URIRef("https://example.org/insurance/Policy"), RDFS.comment,
                          Literal("Unreviewed change after release digest calculation.")))
    else:
        bundle.profile.fields[0].description = "Unreviewed description after digest calculation."

    def unexpected_connection():
        raise AssertionError("A mutated ontology reached database access")

    with pytest.raises(ValueError, match="changed after its release digest"):
        PostgreSQLGraphProjector(unexpected_connection, bundle, authorize_scope=lambda _: True)


def test_projector_detaches_later_caller_mutation(projector, sample):
    from rdflib import Literal, RDFS, URIRef
    before = projector.rebuild(sample.scope)
    original_profile = projector.bundle.profile.model_dump()
    original_graph = set(projector.bundle.graph)
    sample.pipeline.bundle.graph.add((URIRef("https://example.org/insurance/Policy"), RDFS.comment,
                                      Literal("Caller mutation must not change a constructed projector.")))
    sample.pipeline.bundle.profile.fields[-1].qualifiers["currency"] = "EUR"
    assert projector.bundle.profile.model_dump() == original_profile
    assert set(projector.bundle.graph) == original_graph
    after = projector.rebuild(sample.scope)
    assert after["generation_id"] == before["generation_id"]
    assert after["ontology_sha256"] == before["ontology_sha256"]
    assert after["replayed"] is True
    assert current(projector, sample.scope)["stale"] is False


def test_repeated_large_qualifiers_exceed_sql_budget_before_payload_fetch(pg_schema, sample, monkeypatch):
    import ontology_fusion.postgres_graph as graph_module
    original = next(v for v in sample.pipeline.store.as_of(
        sample.scope, valid_at=demo.VALID_AUGUST, known_at=demo.KNOWN_AFTER)
        if v.slot.predicate == demo.LIMIT_PREDICATE)
    scope = replace(sample.scope, knowledge_base_id="budget-negative")
    slot = FactSlot(original.slot.subject, original.slot.predicate,
                    {**original.slot.qualifiers, "test-padding": "x" * 8_000})
    # Four temporal variants of one sample assertion amplify an 8 KB qualifier
    # stored only once in the slot table. The budget must count its use in history.
    for index in range(4):
        sample.pipeline.store.commit(
            scope, FactInput(slot, original.value, original.valid_from, original.valid_to,
                             original.evidence, original.ontology_version),
            recorded_at=f"2026-11-0{index + 3}T00:00:00Z",
            command_id=f"qualifier-budget-{index}", expected_revision=index,
        )
    monkeypatch.setattr(graph_module, "SOURCE_BYTE_BUDGET", 20_000)
    statements = []

    class AggregateOnlyCursor:
        def __init__(self, cursor):
            self.cursor = cursor

        def execute(self, statement, params=None):
            normalized = " ".join(str(statement).lower().split())
            statements.append(normalized)
            reads_source = "from of_versions" in normalized or "from of_slots" in normalized
            if reads_source and not normalized.startswith("select count("):
                raise AssertionError("Payload query executed before SQL preflight rejected its byte budget")
            self.cursor.execute(statement, params)
            return self

        def __getattr__(self, name):
            return getattr(self.cursor, name)

    class AggregateOnlyConnection:
        def __init__(self):
            self.connection = pg_schema.connect()

        def cursor(self):
            return AggregateOnlyCursor(self.connection.cursor())

        def __getattr__(self, name):
            return getattr(self.connection, name)

    projector = graph_module.PostgreSQLGraphProjector(
        AggregateOnlyConnection, sample.pipeline.bundle, authorize_scope=lambda candidate: candidate == scope,
    )
    with pytest.raises(graph_module.ProjectionLimitExceeded, match="byte budget"):
        projector.rebuild(scope)
    assert any("bounded_versions" in statement for statement in statements)
    assert any("bounded_slots" in statement for statement in statements)


def test_authorization_is_checked_before_opening_database():
    from ontology_fusion.postgres_graph import PostgreSQLGraphProjector
    bundle = OntologyBundle.load(ROOT / "ontology/baseline")

    def unexpected_connection():
        raise AssertionError("Unauthorized request reached the database")

    projector = PostgreSQLGraphProjector(unexpected_connection, bundle, authorize_scope=lambda _: False)
    scope = Scope("demo-tenant", "insurance", "submission-001")
    with pytest.raises(PermissionError):
        projector.rebuild(scope)
    with pytest.raises(PermissionError):
        current(projector, scope)


def test_neighborhood_has_only_business_edges_and_bounded_budget(projector, sample):
    from ontology_fusion.postgres_graph import ProjectionLimitExceeded
    projector.rebuild(sample.scope)
    full = current(projector, sample.scope)
    policy = next(a["subject_iri"] for a in full["assertions"]
                  if a["predicate_iri"] == "https://example.org/insurance/PolicyNumber")
    predicates = tuple(r.predicate for r in sample.pipeline.bundle.profile.relationships)
    graph = projector.neighbors(sample.scope, start_iri=policy, predicates=predicates,
                                valid_at=demo.VALID_AUGUST, known_at=demo.KNOWN_AFTER)
    assert len(graph["edges"]) == 2
    assert len(graph["nodes"]) == 3
    assert all(edge["kind"] == "relationship" for edge in graph["edges"])
    assert all(edge["predicate_iri"] != str(RDF.type) for edge in graph["edges"])
    assert all(node["supporting_version_ids"] for node in graph["nodes"])
    with pytest.raises((ProjectionLimitExceeded, ValueError)):
        projector.neighbors(sample.scope, start_iri=policy, predicates=predicates,
                            valid_at=demo.VALID_AUGUST, known_at=demo.KNOWN_AFTER, max_edges=1)
    with pytest.raises(ValueError):
        projector.neighbors(sample.scope, start_iri=policy, predicates=(str(RDF.type),),
                            valid_at=demo.VALID_AUGUST, known_at=demo.KNOWN_AFTER)
    with pytest.raises((ProjectionLimitExceeded, ValueError)):
        current(projector, sample.scope, limit=1)


def test_missing_generation_and_wrong_scope_fail_closed(pg_schema, sample):
    from ontology_fusion.postgres_graph import PostgreSQLGraphProjector, ProjectionMissing
    projector = PostgreSQLGraphProjector(pg_schema.connect, sample.pipeline.bundle,
                                         authorize_scope=lambda scope: scope == sample.scope)
    with pytest.raises(ProjectionMissing):
        current(projector, sample.scope)
    for field in ("tenant_id", "knowledge_base_id", "submission_id"):
        wrong = replace(sample.scope, **{field: "unrelated-scope"})
        with pytest.raises(PermissionError):
            projector.rebuild(wrong)
        with pytest.raises(PermissionError):
            current(projector, wrong)


def test_composite_foreign_key_prevents_cross_scope_version_link(pg_schema, projector, sample):
    import psycopg
    projector.rebuild(sample.scope)
    original = sample.pipeline.store.history(sample.scope)[0]
    wrong_scope = replace(sample.scope, tenant_id="other-tenant")
    other = sample.pipeline.store.commit(
        wrong_scope,
        FactInput(original.slot, original.value, original.valid_from, original.valid_to,
                  original.evidence, original.ontology_version),
        recorded_at="2026-11-01T00:00:00Z", command_id="cross-scope-fk-negative", expected_revision=0,
    )
    with pg_schema.connect() as connection:
        connection.execute("SELECT set_config('app.scope_key', %s, true)", (sample.scope.key,))
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            connection.execute("""UPDATE of_graph_assertions SET version_id = %s
                                   WHERE scope_key = %s AND version_id = %s""",
                               (other.version_ids[0], sample.scope.key, original.version_id))


def test_rls_rejects_unset_and_wrong_scope_for_nonowner(pg_schema, projector, sample):
    import psycopg
    from psycopg import sql
    projector.rebuild(sample.scope)
    dsn = os.environ["FUSION_TEST_POSTGRES_DSN"]
    role = "of_graph_reader_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as admin:
        can_create = admin.execute(
            "SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname = current_user"
        ).fetchone()[0]
        if not can_create:
            pytest.skip("RLS role test needs CREATEROLE on the disposable test DB")
        admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(role)))
        try:
            admin.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                sql.Identifier(pg_schema.name), sql.Identifier(role)))
            admin.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(
                sql.Identifier(pg_schema.name), sql.Identifier(role)))
            with pg_schema.connect() as reader:
                reader.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
                assert reader.execute("SELECT count(*) FROM of_graph_assertions").fetchone()[0] == 0
                reader.execute("SELECT set_config('app.scope_key', %s, true)", ("wrong-scope",))
                assert reader.execute("SELECT count(*) FROM of_graph_assertions").fetchone()[0] == 0
                reader.execute("SELECT set_config('app.scope_key', %s, true)", (sample.scope.key,))
                assert reader.execute("SELECT count(*) FROM of_graph_assertions").fetchone()[0] > 0
        finally:
            admin.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(
                sql.Identifier(pg_schema.name), sql.Identifier(role)))
            admin.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(
                sql.Identifier(pg_schema.name), sql.Identifier(role)))
            admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def test_scope_lock_orders_rebuild_after_inflight_correction(pg_schema, projector, sample):
    """The reader must see a correction committed while its lock acquisition waits."""
    from ontology_fusion.postgres_graph import PostgreSQLGraphProjector
    before = projector.rebuild(sample.scope)
    fact = next(v for v in sample.pipeline.store.as_of(
        sample.scope, valid_at=demo.VALID_AUGUST, known_at=demo.KNOWN_AFTER)
        if v.slot.predicate == demo.LIMIT_PREDICATE)
    started = Event()

    def reader_connection():
        connection = pg_schema.connect()
        started.set()
        return connection

    waiting_projector = PostgreSQLGraphProjector(reader_connection, sample.pipeline.bundle,
                                                authorize_scope=lambda scope: scope == sample.scope)
    with pg_schema.connect() as writer:
        writer.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (sample.scope.key,))
        # Simulate a canonical committed close without publishing a new slot revision.
        # This specifically proves the source digest covers mutable recorded_to.
        writer.execute("UPDATE of_versions SET recorded_to = %s WHERE version_id = %s",
                       ("2026-11-15T00:00:00.000000Z", fact.version_id))
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(waiting_projector.rebuild, sample.scope)
            assert started.wait(timeout=3)
            deadline = time.monotonic() + 3
            with pg_schema.connect() as inspector:
                while time.monotonic() < deadline:
                    waiting = inspector.execute("""SELECT EXISTS (
                        SELECT 1 FROM pg_locks WHERE locktype='advisory' AND NOT granted)""").fetchone()[0]
                    if waiting:
                        break
                    time.sleep(0.02)
                assert waiting, "Projection did not block on the in-flight scope lock"
            writer.commit()
            after = future.result(timeout=10)
    assert after["generation_id"] != before["generation_id"]
    assert after["canonical_sha256"] != before["canonical_sha256"]
    # At the earlier knowledge time the version is retained with the newly closed bound.
    snapshot = projector.snapshot(sample.scope, valid_at=demo.VALID_AUGUST,
                                   known_at=demo.KNOWN_BEFORE)
    assert limit_assertion(snapshot)["recorded_to"].startswith("2026-11-15")


def test_conflicting_canonical_version_is_not_silently_projected(pg_schema, projector, sample):
    from ontology_fusion.postgres_graph import ProjectionIntegrityError
    first = projector.rebuild(sample.scope)
    with pg_schema.connect() as connection:
        # Deliberate corruption of the sample at a trust boundary, not a second sample.
        connection.execute("""INSERT INTO of_versions
            (version_id,scope_key,slot_key,value_json,valid_from,valid_to,recorded_from,recorded_to,
             evidence_json,ontology_version,revision,derived_from)
            SELECT %s,scope_key,slot_key,value_json,valid_from,valid_to,recorded_from,recorded_to,
                   evidence_json,ontology_version,revision,derived_from
              FROM of_versions WHERE scope_key=%s AND recorded_to IS NULL LIMIT 1""",
                           (str(uuid4()), sample.scope.key))
    with pytest.raises(ProjectionIntegrityError):
        projector.rebuild(sample.scope)
    with pg_schema.connect() as connection:
        connection.execute("SELECT set_config('app.scope_key', %s, true)", (sample.scope.key,))
        assert connection.execute("SELECT generation_id FROM of_graph_active").fetchone()[0] == first["generation_id"]
