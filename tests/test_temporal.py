"""Temporal invariants; all evidence comes from the one supplied submission."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest

from ontology_fusion.temporal import (
    AzureSQLFactStore, Evidence, FactInput, FactSlot, IdempotencyConflict,
    Scope, SQLiteFactStore, TemporalConflict, iso,
)


ROOT = Path(__file__).resolve().parents[1]
SCOPE = Scope("demo-tenant", "insurance", "GL-2026-001")
SLOT = FactSlot("urn:policy:GL-2026-001", "https://example.org/ontology/insurance/LimitAmount",
                {"basis": "each-occurrence", "currency": "USD"})


def sample_fact(value=2_000_000, valid_from="2026-01-01T00:00:00Z", valid_to=None):
    raw = (ROOT / "examples/submission/submission.md").read_bytes()
    evidence = Evidence("submission", "text:0", raw.decode(), sha256(raw).hexdigest())
    return FactInput(SLOT, value, valid_from, valid_to, (evidence,), "insurance/1.0.0")


class TemporalTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteFactStore()

    def tearDown(self):
        self.store.close()

    def commit(self, fact, known="2026-03-01T00:00:00Z", command="initial", expected=0):
        return self.store.commit(SCOPE, fact, recorded_at=known, command_id=command, expected_revision=expected)

    def value(self, valid, known):
        return [v.value for v in self.store.as_of(SCOPE, valid_at=valid, known_at=known)]

    def test_late_correction_preserves_both_clocks_and_three_segments(self):
        self.commit(sample_fact(1_900_000))
        self.commit(sample_fact(2_000_000, "2026-07-01T00:00:00Z", "2027-01-01T00:00:00Z"),
                    known="2026-09-01T00:00:00Z", command="correction", expected=1)
        self.assertEqual(self.value("2026-08-01T00:00:00Z", "2026-08-15T00:00:00Z"), [1_900_000])
        self.assertEqual(self.value("2026-08-01T00:00:00Z", "2026-09-01T00:00:00Z"), [2_000_000])
        self.assertEqual(self.value("2026-06-01T00:00:00Z", "2026-09-01T00:00:00Z"), [1_900_000])
        self.assertEqual(self.value("2027-01-01T00:00:00Z", "2026-09-01T00:00:00Z"), [1_900_000])
        history = self.store.history(SCOPE)
        self.assertEqual(len(history), 4)
        self.assertEqual(len([v for v in history if v.recorded_to is None]), 3)
        self.assertEqual(len([v for v in history if v.derived_from]), 2)

    def test_half_open_boundaries_and_unknown_past(self):
        self.commit(sample_fact(valid_to="2027-01-01T00:00:00Z"))
        self.assertEqual(self.value("2026-01-01T00:00:00Z", "2026-03-01T00:00:00Z"), [2_000_000])
        self.assertEqual(self.value("2027-01-01T00:00:00Z", "2026-03-01T00:00:00Z"), [])
        self.assertEqual(self.value("2026-01-01T00:00:00Z", "2026-02-28T23:59:59Z"), [])

    def test_correction_spanning_multiple_current_segments(self):
        self.commit(sample_fact(1_900_000, valid_to="2026-06-01T00:00:00Z"))
        self.commit(sample_fact(2_000_000, "2026-07-01T00:00:00Z"),
                    known="2026-03-02T00:00:00Z", command="second", expected=1)
        self.commit(sample_fact(2_100_000, "2026-05-01T00:00:00Z", "2026-08-01T00:00:00Z"),
                    known="2026-03-03T00:00:00Z", command="third", expected=2)
        self.assertEqual(self.value("2026-06-15T00:00:00Z", "2026-03-03T00:00:00Z"), [2_100_000])
        self.assertEqual(self.value("2026-08-01T00:00:00Z", "2026-03-03T00:00:00Z"), [2_000_000])
        self.assertEqual(self.value("2026-04-01T00:00:00Z", "2026-03-03T00:00:00Z"), [1_900_000])

    def test_exact_replay_and_changed_payload_conflict(self):
        first = self.commit(sample_fact())
        replay = self.commit(sample_fact())
        self.assertTrue(replay.replayed)
        self.assertEqual(first.version_ids, replay.version_ids)
        self.assertEqual(len(self.store.history(SCOPE)), 1)
        self.assertEqual(len(self.store.pending_outbox(SCOPE)), 1)
        with self.assertRaises(IdempotencyConflict):
            self.commit(sample_fact(1_900_000))
        # Recorded time is immutable command data too: retry keeps the original.
        with self.assertRaises(IdempotencyConflict):
            self.commit(sample_fact(), known="2026-03-02T00:00:00Z")

    def test_atomic_batch_replay_and_payload_identity(self):
        second = replace(sample_fact("Cedar Bridge Manufacturing LLC"),
                         slot=FactSlot(SLOT.subject, "https://example.org/ontology/insurance/NamedInsured"))
        facts = [sample_fact(), second]
        results = self.store.commit_many(SCOPE, facts, recorded_at="2026-03-01T00:00:00Z",
                                         command_id="submission-approval", expected_revisions=[0, 0])
        replay = self.store.commit_many(SCOPE, facts, recorded_at="2026-03-01T00:00:00Z",
                                        command_id="submission-approval", expected_revisions=[0, 0])
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r.replayed for r in replay))
        self.assertEqual(len(self.store.history(SCOPE)), 2)
        self.assertEqual(len(self.store.pending_outbox(SCOPE)), 2)
        with self.assertRaises(IdempotencyConflict):
            self.store.commit_many(SCOPE, facts[:1], recorded_at="2026-03-01T00:00:00Z",
                                   command_id="submission-approval", expected_revisions=[0])

    def test_failed_second_fact_rolls_back_whole_batch(self):
        second = replace(sample_fact("Cedar Bridge Manufacturing LLC"),
                         slot=FactSlot(SLOT.subject, "https://example.org/ontology/insurance/NamedInsured"))
        with self.assertRaises(TemporalConflict):
            self.store.commit_many(SCOPE, [sample_fact(), second], recorded_at="2026-03-01T00:00:00Z",
                                   command_id="approval", expected_revisions=[0, 1])
        self.assertEqual(self.store.history(SCOPE), [])
        self.assertEqual(self.store.pending_outbox(SCOPE), [])
        self.assertEqual(self.store.revision(SCOPE, SLOT), 0)
        # A failed transaction did not reserve its command ID or child commands.
        results = self.store.commit_many(SCOPE, [sample_fact(), second], recorded_at="2026-03-01T00:00:00Z",
                                         command_id="approval", expected_revisions=[0, 0])
        self.assertFalse(any(r.replayed for r in results))

    def test_conflicts_do_not_change_history_revision_or_outbox(self):
        self.commit(sample_fact())
        with self.assertRaises(TemporalConflict):
            self.commit(sample_fact(), command="stale", expected=0, known="2026-03-02T00:00:00Z")
        with self.assertRaises(TemporalConflict):
            self.commit(sample_fact(), command="backdated", expected=1, known="2026-02-01T00:00:00Z")
        self.assertEqual(self.store.revision(SCOPE, SLOT), 1)
        self.assertEqual(len(self.store.pending_outbox(SCOPE)), 1)
        self.assertEqual(len(self.store.history(SCOPE)), 1)

    def test_tenant_and_knowledge_base_and_submission_isolation(self):
        initial = self.commit(sample_fact())
        for wrong_scope in (replace(SCOPE, tenant_id="another-tenant"),
                            replace(SCOPE, knowledge_base_id="other-kb"),
                            replace(SCOPE, submission_id="other-submission")):
            self.assertEqual(self.store.history(wrong_scope), [])
            self.assertEqual(self.store.pending_outbox(wrong_scope), [])
            self.assertEqual(self.store.revision(wrong_scope, SLOT), 0)
            self.assertFalse(self.store.mark_delivered(wrong_scope, initial.event_id))
        self.assertEqual(len(self.store.pending_outbox(SCOPE)), 1)

    def test_outbox_acknowledgement_is_idempotent(self):
        result = self.commit(sample_fact())
        self.assertTrue(self.store.mark_delivered(SCOPE, result.event_id))
        self.assertFalse(self.store.mark_delivered(SCOPE, result.event_id))
        self.assertEqual(self.store.pending_outbox(SCOPE), [])

    def test_qualifiers_and_relationship_objects_are_slot_identity(self):
        self.assertEqual(SLOT.key, FactSlot(SLOT.subject, SLOT.predicate, {"currency": "USD", "basis": "each-occurrence"}).key)
        self.assertNotEqual(SLOT.key, FactSlot(SLOT.subject, SLOT.predicate, {"basis": "aggregate", "currency": "USD"}).key)
        first = FactSlot(SLOT.subject, "urn:rel:hasCoverage", object_entity="urn:coverage:gl")
        second = FactSlot(SLOT.subject, "urn:rel:hasCoverage", object_entity="urn:coverage:property")
        self.assertNotEqual(first.key, second.key)
        with self.assertRaises(ValueError):
            replace(sample_fact(), slot=first, value="urn:coverage:wrong")

    def test_timestamp_normalization_and_invalid_intervals(self):
        self.assertEqual(iso("2026-01-01T07:00:00+07:00"), "2026-01-01T00:00:00.000000Z")
        with self.assertRaises(ValueError):
            sample_fact(valid_from="2026-01-01")
        with self.assertRaises(ValueError):
            sample_fact(valid_to="2026-01-01T00:00:00Z")
        with self.assertRaises(ValueError):
            sample_fact(float("nan"))
        with self.assertRaises(ValueError):
            replace(sample_fact(), evidence=())

    def test_external_mutation_cannot_rewrite_saved_values_or_evidence(self):
        supplied_value = {"value": "2000000", "datatype": "http://www.w3.org/2001/XMLSchema#decimal"}
        supplied_qualifiers = {"basis": "each-occurrence", "currency": "USD"}
        fact = replace(sample_fact(supplied_value), slot=FactSlot(SLOT.subject, SLOT.predicate, supplied_qualifiers))
        supplied_value["value"] = "0"
        supplied_qualifiers["currency"] = "EUR"
        self.commit(fact)
        fact.value["value"] = "999"
        fact.slot.qualifiers["currency"] = "GBP"
        result = self.store.history(SCOPE)[0]
        self.assertEqual(result.value["value"], "2000000")
        self.assertEqual(result.slot.qualifiers["currency"], "USD")
        original_hash = result.evidence[0].sha256
        # The returned DTO is detached from storage too.
        result.value["value"] = "1"
        again = self.store.history(SCOPE)[0]
        self.assertEqual(again.value["value"], "2000000")
        self.assertEqual(again.evidence[0].sha256, original_hash)

    def test_reopen_persists_history_and_idempotency(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "facts.db"
            first = SQLiteFactStore(path)
            result = first.commit(SCOPE, sample_fact(), recorded_at="2026-03-01T00:00:00Z", command_id="one", expected_revision=0)
            first.close()
            second = SQLiteFactStore(path)
            try:
                replay = second.commit(SCOPE, sample_fact(), recorded_at="2026-03-01T00:00:00Z", command_id="one", expected_revision=0)
                self.assertTrue(replay.replayed)
                self.assertEqual(result.version_ids, replay.version_ids)
            finally:
                second.close()

    def test_two_writers_same_expected_revision_have_one_winner(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "facts.db"
            first, second = SQLiteFactStore(path), SQLiteFactStore(path)
            def attempt(store, command):
                try:
                    store.commit(SCOPE, sample_fact(), recorded_at="2026-03-01T00:00:00Z", command_id=command, expected_revision=0)
                    return "committed"
                except TemporalConflict:
                    return "conflict"
            try:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [pool.submit(attempt, first, "first"), pool.submit(attempt, second, "second")]
                    self.assertCountEqual([f.result() for f in futures], ["committed", "conflict"])
                self.assertEqual(len(first.history(SCOPE)), 1)
            finally:
                first.close()
                second.close()

    def test_fault_before_outbox_rolls_back_entire_commit(self):
        store = self.store
        original_session = store._session
        class FaultCursor:
            def __init__(self, cursor):
                self.cursor = cursor
            def execute(self, sql, params=()):
                if "INSERT INTO of_outbox" in sql:
                    raise RuntimeError("simulated storage failure")
                return self.cursor.execute(sql, params)
        @contextmanager
        def fail_session(**kwargs):
            with original_session(**kwargs) as cursor:
                yield FaultCursor(cursor)
        store._session = fail_session
        with self.assertRaisesRegex(RuntimeError, "simulated"):
            self.commit(sample_fact())
        store._session = original_session
        self.assertEqual(store.history(SCOPE), [])
        self.assertEqual(store.revision(SCOPE, SLOT), 0)
        self.assertEqual(store.pending_outbox(SCOPE), [])

    def test_azure_sql_session_requires_transaction_and_rolls_back_lock_failure(self):
        class Cursor:
            def __init__(self):
                self.statements = []
                self.closed = False
            def execute(self, sql, params=()):
                self.statements.append((sql, params))
                return self
            def fetchone(self):
                return (-1,)
            def close(self):
                self.closed = True
        class Connection:
            autocommit = False
            def __init__(self):
                self.c = Cursor()
                self.rolled_back = self.committed = self.closed = False
            def cursor(self):
                return self.c
            def rollback(self):
                self.rolled_back = True
            def commit(self):
                self.committed = True
            def close(self):
                self.closed = True
        connection = Connection()
        store = AzureSQLFactStore(lambda: connection)
        with self.assertRaises(TemporalConflict):
            store.commit(SCOPE, sample_fact(), recorded_at="2026-03-01T00:00:00Z", command_id="one", expected_revision=0)
        self.assertTrue(connection.rolled_back and connection.closed and connection.c.closed)
        self.assertFalse(connection.committed)
        self.assertTrue(any("@LockOwner='Transaction'" in s[0] for s in connection.c.statements))


if __name__ == "__main__":
    unittest.main()
