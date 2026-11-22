"""Optional live PostgreSQL tests; run with FUSION_TEST_POSTGRES_DSN."""
import os
from datetime import datetime, timezone
import pytest
from ontology_fusion.temporal import PostgreSQLFactStore, Scope, FactSlot, Evidence, FactInput, IdempotencyConflict, TemporalConflict


def test_postgres_roundtrip():
    psycopg = pytest.importorskip("psycopg")
    dsn = os.getenv("FUSION_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set FUSION_TEST_POSTGRES_DSN for a migrated disposable PostgreSQL database")
    store = PostgreSQLFactStore(lambda: psycopg.connect(dsn, autocommit=False))
    from uuid import uuid4
    scope = Scope("tenant-" + uuid4().hex, "kb", "submission")
    slot = FactSlot("https://example.org/policy/1", "https://example.org/limit")
    evidence = Evidence("pdf", "page:1", "two million", "0" * 64)
    fact = FactInput(slot, 2000000, "2026-01-01T00:00:00Z", evidence=(evidence,), ontology_version="v1")
    now = datetime.now(timezone.utc)
    first = store.commit(scope, fact, recorded_at=now, command_id="first", expected_revision=0)
    assert first.revision == 1
    assert store.commit(scope, fact, recorded_at=now, command_id="first", expected_revision=0).replayed
    assert store.as_of(scope, valid_at="2026-03-01T00:00:00Z", known_at=now)[0].value == 2000000
    assert len(store.pending_outbox(scope)) == 1
    assert store.mark_delivered(scope, first.event_id)
    assert not store.pending_outbox(scope)
    with pytest.raises(TemporalConflict):
        store.commit(scope, fact, recorded_at=now, command_id="stale", expected_revision=0)
    with pytest.raises(IdempotencyConflict):
        changed = FactInput(slot, 3000000, "2026-01-01T00:00:00Z", evidence=(evidence,), ontology_version="v1")
        store.commit(scope, changed, recorded_at=now, command_id="first", expected_revision=0)
