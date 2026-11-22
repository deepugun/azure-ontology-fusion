"""Broker failure injection with the one submission and actual RDF/SQLite code."""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from rdflib import BNode, Dataset, Graph, Literal, RDF, URIRef

from ontology_fusion.archive import LocalArchive
from ontology_fusion.temporal import SQLiteFactStore
from ontology_fusion.worker import GraphProjector, OutboxDispatcher, ProjectionWorker
from test_temporal import SCOPE, sample_fact


class Sender:
    def __init__(self, fail=False):
        self.messages = []
        self.fail = fail
    def send_messages(self, message, timeout):
        if self.fail:
            raise RuntimeError("network failure with potentially sensitive content")
        self.messages.append(message)


def message_factory(body, **kwargs):
    return SimpleNamespace(body=[body.encode()], delivery_count=1, auto_renew_error=None, **kwargs)


class Receiver:
    def __init__(self, messages, complete_fails=False):
        self.messages = messages
        self.complete_fails = complete_fails
        self.completed, self.abandoned, self.dead_letters = [], [], []
    def receive_messages(self, **kwargs):
        return self.messages
    def complete_message(self, message):
        if self.complete_fails:
            raise RuntimeError("lock lost")
        self.completed.append(message)
    def abandon_message(self, message):
        self.abandoned.append(message)
    def dead_letter_message(self, message, **kwargs):
        self.dead_letters.append((message, kwargs))


class Renewer:
    def __init__(self):
        self.registered = []
    def register(self, receiver, message, **kwargs):
        self.registered.append((receiver, message, kwargs))


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteFactStore()
        self.result = self.store.commit(SCOPE, sample_fact(), recorded_at="2026-11-01T00:00:00Z", command_id="sample", expected_revision=0)
        self.temp = tempfile.TemporaryDirectory()
        self.archive = LocalArchive(Path(self.temp.name))
        self.projector = GraphProjector(self.store, self.archive)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def messages(self):
        sender = Sender()
        OutboxDispatcher(self.store, sender, message_factory=message_factory).dispatch(SCOPE)
        return sender.messages

    def worker(self, receiver, projector=None, authorizer=None):
        return ProjectionWorker(receiver, projector or self.projector,
                                authorize_scope=authorizer or (lambda scope: scope == SCOPE), lock_renewer=Renewer())

    def test_sender_uses_event_id_and_acknowledges_only_after_broker_acceptance(self):
        sender = Sender(fail=True)
        dispatcher = OutboxDispatcher(self.store, sender, message_factory=message_factory)
        with self.assertRaises(RuntimeError):
            dispatcher.dispatch(SCOPE)
        self.assertEqual(len(self.store.pending_outbox(SCOPE)), 1)
        sender.fail = False
        self.assertEqual(dispatcher.dispatch(SCOPE), 1)
        self.assertEqual(sender.messages[0].message_id, self.result.event_id)
        self.assertEqual(self.store.pending_outbox(SCOPE), [])

    def test_crash_after_send_can_republish_same_message_id_without_losing_data(self):
        sender = Sender()
        original_ack = self.store.mark_delivered
        self.store.mark_delivered = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("SQL unavailable"))
        dispatcher = OutboxDispatcher(self.store, sender, message_factory=message_factory)
        with self.assertRaises(RuntimeError):
            dispatcher.dispatch(SCOPE)
        self.store.mark_delivered = original_ack
        dispatcher.dispatch(SCOPE)
        self.assertEqual(len(sender.messages), 2)
        self.assertEqual(sender.messages[0].message_id, sender.messages[1].message_id)
        receiver = Receiver(sender.messages)
        self.assertEqual(self.worker(receiver).run_once().completed, 2)
        self.assertEqual(len(list(Path(self.temp.name).rglob("*.nq"))), 1)

    def test_projector_is_content_addressed_and_valid_nquads_with_multiline_quotes(self):
        first = self.projector.rebuild(SCOPE)
        second = self.projector.rebuild(SCOPE)
        self.assertEqual(first, second)
        graph_bytes = self.archive.read(first["graph"]["key"])
        restored = Dataset().parse(data=graph_bytes, format="nquads")
        self.assertGreater(len(restored), 10)
        self.assertIn(b"\\n", graph_bytes)  # Evidence includes the whole multiline submission.
        self.assertEqual(len(list(Path(self.temp.name).rglob("*.nq"))), 1)

    def test_ontology_blank_nodes_have_stable_projection_bytes(self):
        graphs = []
        for _ in range(2):
            ontology = Graph()
            blank = BNode()
            ontology.add((URIRef("urn:class:Coverage"), URIRef("urn:restriction"), blank))
            ontology.add((blank, RDF.type, URIRef("urn:Restriction")))
            ontology.add((blank, URIRef("urn:label"), Literal("qualifier")))
            graphs.append(GraphProjector(self.store, self.archive, ontology=ontology).rebuild(SCOPE)["graph_sha256"])
        self.assertEqual(graphs[0], graphs[1])

    def test_worker_renews_and_completes_only_after_artifacts_are_durable(self):
        receiver = Receiver(self.messages())
        worker = self.worker(receiver)
        result = worker.run_once()
        self.assertEqual(result.completed, 1)
        self.assertEqual(len(worker.renewer.registered), 1)
        self.assertEqual(len(list(Path(self.temp.name).rglob("*.nq"))), 1)

    def test_retry_then_dead_letter_has_generic_error_without_document_text(self):
        messages = self.messages()
        class FailingProjector:
            def rebuild(self, scope):
                raise RuntimeError("Cedar Bridge sensitive document text")
        receiver = Receiver(messages)
        worker = self.worker(receiver, FailingProjector())
        self.assertEqual(worker.run_once().abandoned, 1)
        self.assertEqual(receiver.completed, [])
        messages[0].delivery_count = 5
        self.assertEqual(worker.run_once().dead_lettered, 1)
        description = receiver.dead_letters[0][1]["error_description"]
        self.assertNotIn("Cedar", description)

    def test_wrong_scope_and_tampered_message_id_fail_before_projector(self):
        messages = self.messages()
        receiver = Receiver(messages)
        self.assertEqual(self.worker(receiver, authorizer=lambda scope: False).run_once().dead_lettered, 1)
        self.assertEqual(list(Path(self.temp.name).rglob("*.nq")), [])
        messages[0].message_id = "00000000-0000-0000-0000-000000000000"
        receiver = Receiver(messages)
        self.assertEqual(self.worker(receiver).run_once().dead_lettered, 1)

    def test_lock_loss_does_not_report_completion(self):
        receiver = Receiver(self.messages(), complete_fails=True)
        result = self.worker(receiver).run_once()
        self.assertEqual(result.completed, 0)
        self.assertEqual(result.abandoned, 1)
        # Projection remains durable, so redelivery is harmless.
        self.assertEqual(len(list(Path(self.temp.name).rglob("*.nq"))), 1)

    def test_oversized_or_non_data_message_is_dead_lettered(self):
        message = self.messages()[0]
        message.body = [b"x" * 65537]
        result = self.worker(Receiver([message])).run_once()
        self.assertEqual(result.dead_lettered, 1)
        self.assertEqual(list(Path(self.temp.name).rglob("*.nq")), [])

    def test_old_event_rebuilds_current_history_after_correction(self):
        messages = self.messages()
        self.store.commit(SCOPE, sample_fact(3_000_000, "2026-07-01T00:00:00Z", "2027-01-01T00:00:00Z"),
                          recorded_at="2026-11-15T00:00:00Z", command_id="endorsement-review", expected_revision=1)
        receiver = Receiver(messages)
        self.assertEqual(self.worker(receiver).run_once().completed, 1)
        manifest_path = next(Path(self.temp.name).rglob("*.json"))
        manifest = json.loads(manifest_path.read_text())
        self.assertEqual(manifest["max_recorded_at"], "2026-11-15T00:00:00.000000Z")
        self.assertEqual(next(iter(manifest["slot_revisions"].values())), 2)


if __name__ == "__main__":
    unittest.main()
