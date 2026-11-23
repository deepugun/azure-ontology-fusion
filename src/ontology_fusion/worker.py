"""At-least-once Service Bus delivery and reproducible RDF graph projection.

These workers consume committed facts, not user-authored ingestion instructions.
Only the trusted application identity should have queue Send access. A worker's
scope authorizer is configured independently of message contents. No event
contains document text, extracted values, credentials or user feedback.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
from typing import Any, Callable, Protocol
from uuid import UUID

from rdflib import Graph
from rdflib.compare import to_canonical_graph

from .graph import build_dataset
from .telemetry import stage_span, traced
from .temporal import Scope, canonical_json, iso, slot_change_times


def _message_factory(body: str, **kwargs):
    from azure.servicebus import ServiceBusMessage
    return ServiceBusMessage(body, **kwargs)


class OutboxDispatcher:
    """Publish then acknowledge SQL outbox rows; never reverse this order.

    If the process crashes after broker acceptance but before SQL acknowledgement,
    it republishes the same event ID. Broker duplicate detection can help within
    its configured window, but the consumer remains idempotent without it.
    """

    def __init__(self, store: Any, sender: Any, *, message_factory: Callable = _message_factory,
                 send_timeout: float = 30):
        if not 0 < send_timeout <= 120:
            raise ValueError("send_timeout must be between 0 and 120 seconds")
        self.store, self.sender = store, sender
        self.message_factory, self.send_timeout = message_factory, send_timeout

    @traced("outbox.dispatch")
    def dispatch(self, scope: Scope, *, limit: int = 100) -> int:
        published = 0
        for item in self.store.pending_outbox(scope, limit=limit):
            event = {"schema_version": 1, "event_id": item["event_id"], **item["payload"]}
            body = canonical_json(event)
            # Publisher validation catches corrupt state before contacting a broker.
            validate_event(body.encode(), item["event_id"], lambda candidate: candidate == scope)
            subject = "ontology-fusion.fact-retracted.v1" if event["type"] == "FactRetracted" else "ontology-fusion.fact-committed.v1"
            message = self.message_factory(body, message_id=item["event_id"], content_type="application/json", subject=subject)
            self.sender.send_messages(message, timeout=self.send_timeout)
            self.store.mark_delivered(scope, item["event_id"])
            published += 1
        return published


def validate_event(raw: bytes, message_id: Any, authorize_scope: Callable[[Scope], bool]) -> tuple[Scope, dict]:
    if not isinstance(raw, bytes) or len(raw) > 64 * 1024:
        raise ValueError("Invalid event size")
    event = json.loads(raw)
    expected_keys = {"schema_version", "event_id", "type", "scope", "slot_key", "revision",
                     "created_version_ids", "closed_version_ids"}
    if not isinstance(event, dict) or set(event) != expected_keys or type(event["schema_version"]) is not int or event["schema_version"] != 1:
        raise ValueError("Unsupported event schema")
    if event["type"] not in ("FactCommitted", "FactRetracted") or not isinstance(event["event_id"], str):
        raise ValueError("Unsupported event type")
    if str(UUID(event["event_id"])) != event["event_id"] or str(message_id) != event["event_id"]:
        raise ValueError("Event ID does not match broker message ID")
    if not isinstance(event["scope"], dict) or set(event["scope"]) != {"tenant_id", "knowledge_base_id", "submission_id"}:
        raise ValueError("Invalid event scope")
    scope = Scope(**event["scope"])
    if not authorize_scope(scope):
        raise ValueError("Event scope is not authorized for this worker")
    if not isinstance(event["slot_key"], str) or not re.fullmatch(r"[0-9a-f]{64}", event["slot_key"]):
        raise ValueError("Invalid slot identifier")
    if type(event["revision"]) is not int or event["revision"] < 1:
        raise ValueError("Invalid revision")
    for field in ("created_version_ids", "closed_version_ids"):
        if not isinstance(event[field], list) or len(event[field]) > 5000:
            raise ValueError("Invalid version ID collection")
        for value in event[field]:
            if not isinstance(value, str) or str(UUID(value)) != value:
                raise ValueError("Invalid version ID")
    if event["type"] == "FactRetracted" and (len(event["closed_version_ids"]) != 1 or len(event["created_version_ids"]) > 2):
        raise ValueError("Retraction must close one version and retain at most two valid-time slices")
    return scope, event


def canonical_nquads(dataset) -> bytes:
    """Deterministically serialize a Dataset, including ontology blank nodes.

    Blank nodes are canonicalized per named graph. The projection builds no
    blank nodes shared between graphs. Fact/evidence identities are stable IRIs.
    """
    lines = []
    for graph in dataset.graphs():
        canonical = to_canonical_graph(graph)
        graph_name = graph.identifier.n3()
        # N-Triples escapes newlines correctly; Literal.n3() could emit Turtle's
        # multiline quotes, which are invalid in an N-Quads line.
        for line in canonical.serialize(format="nt").splitlines():
            if line.strip():
                lines.append(f"{line.rstrip().removesuffix('.').rstrip()} {graph_name} .")
    return ("\n".join(sorted(lines)) + "\n").encode()


class GraphProjector:
    """Rebuild scoped history into immutable, content-addressed Blob/OneLake files.

    ``artifacts`` supplies put_immutable(relative_path,bytes,content_type), matching
    the application LocalArchive/AzureBlobStore/OneLakeFiles contract. There is
    intentionally no mutable latest pointer: a late worker cannot replace a
    newer projection. Online answers always consult the canonical fact store.
    """

    def __init__(self, store: Any, artifacts: Any, *, ontology: Graph | None = None):
        self.store, self.artifacts, self.ontology = store, artifacts, ontology

    def rebuild(self, scope: Scope) -> dict[str, Any]:
        versions = self.store.history(scope)
        dataset = build_dataset(scope, versions, self.ontology)
        content = canonical_nquads(dataset)
        digest = sha256(content).hexdigest()
        path = f"projections/{scope.key}/graphs/{digest}.nq"
        graph_artifact = self.artifacts.put_immutable(path, content, "application/n-quads")
        by_slot = {}
        for version in versions:
            by_slot.setdefault(version.slot.key, []).append(version)
        changes = {key: slot_change_times(members) for key, members in by_slot.items()}
        manifest = {
            "schema_version": 1, "scope": asdict(scope), "graph_sha256": digest,
            "graph_path": path, "fact_versions": len(versions),
            "ontology_versions": sorted({v.ontology_version for v in versions}),
            "max_recorded_at": max((iso(times[-1]) for times in changes.values()), default=None),
            "slot_revisions": {key: len(times) for key, times in changes.items()},
            "query_semantics": "Select a valid_at and known_at; never union all historical graphs as current truth.",
        }
        manifest_bytes = canonical_json(manifest).encode()
        manifest_path = f"projections/{scope.key}/manifests/{sha256(manifest_bytes).hexdigest()}.json"
        manifest_artifact = self.artifacts.put_immutable(manifest_path, manifest_bytes, "application/json")
        return {"graph": graph_artifact, "manifest": manifest_artifact, "graph_sha256": digest,
                "fact_versions": len(versions)}


@dataclass
class WorkerResult:
    completed: int = 0
    abandoned: int = 0
    dead_lettered: int = 0
    settlement_failed: int = 0


class ProjectionTarget(Protocol):
    """A durable, idempotent scope rebuild, implemented by RDF and PostgreSQL targets."""

    def rebuild(self, scope: Scope) -> dict[str, Any]: ...


class ProjectionWorker:
    """Peek-lock worker with bounded renewal, retries and PII-free dead letters."""

    def __init__(self, receiver: Any, projector: ProjectionTarget, *, authorize_scope: Callable[[Scope], bool],
                 lock_renewer: Any = None, max_attempts: int = 5, renewal_seconds: int = 120):
        if not 1 <= max_attempts <= 100 or not 1 <= renewal_seconds <= 3600:
            raise ValueError("Invalid worker retry/renewal bounds")
        self.receiver, self.projector, self.authorize_scope = receiver, projector, authorize_scope
        self.max_attempts, self.renewal_seconds = max_attempts, renewal_seconds
        self._owns_renewer = lock_renewer is None
        if lock_renewer is None:
            from azure.servicebus import AutoLockRenewer
            lock_renewer = AutoLockRenewer(max_lock_renewal_duration=renewal_seconds)
        self.renewer = lock_renewer

    @staticmethod
    def _body(message: Any) -> bytes:
        body = message.body
        if isinstance(body, bytes):
            return body
        if isinstance(body, str):
            return body.encode()
        chunks, total = [], 0
        for part in body:
            if not isinstance(part, bytes):
                raise ValueError("Only AMQP data messages are accepted")
            total += len(part)
            if total > 64 * 1024:
                raise ValueError("Event exceeds message size bound")
            chunks.append(part)
        return b"".join(chunks)

    @traced("worker.poll")
    def run_once(self, *, max_messages: int = 10, max_wait_time: float = 5) -> WorkerResult:
        if not 1 <= max_messages <= 100 or not 0 < max_wait_time <= 60:
            raise ValueError("Invalid receive bounds")
        messages = self.receiver.receive_messages(max_message_count=max_messages, max_wait_time=max_wait_time)
        result = WorkerResult()
        # Register the whole bounded batch immediately; later items also hold locks.
        for message in messages:
            self.renewer.register(self.receiver, message, max_lock_renewal_duration=self.renewal_seconds)
        for message in messages:
            try:
                scope, _event = validate_event(self._body(message), message.message_id, self.authorize_scope)
            except (ValueError, TypeError, UnicodeError, AttributeError):
                try:
                    self.receiver.dead_letter_message(message, reason="InvalidProjectionEvent",
                                                      error_description="Message failed schema or scope validation.")
                    result.dead_lettered += 1
                except Exception:
                    result.settlement_failed += 1
                continue
            try:
                with stage_span("worker.project"):
                    self.projector.rebuild(scope)
                if getattr(message, "auto_renew_error", None):
                    raise RuntimeError("Message lock renewal failed")
                self.receiver.complete_message(message)
                result.completed += 1
            except Exception:
                # Do not log an exception string: storage/SDK errors can contain
                # source text, endpoint query strings, or secret material.
                try:
                    attempts = int(getattr(message, "delivery_count", 1) or 1)
                    if attempts >= self.max_attempts:
                        self.receiver.dead_letter_message(message, reason="ProjectionAttemptsExceeded",
                                                          error_description="Projection failed after the configured delivery limit.")
                        result.dead_lettered += 1
                    else:
                        self.receiver.abandon_message(message)
                        result.abandoned += 1
                except Exception:
                    # A lost lock is left to expire/redeliver; no fake completion.
                    result.settlement_failed += 1
        return result

    def close(self):
        if self._owns_renewer:
            self.renewer.close()
