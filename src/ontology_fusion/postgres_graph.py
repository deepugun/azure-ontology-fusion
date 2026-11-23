"""Scoped PostgreSQL graph generations derived from canonical bitemporal facts.

This is an asserted-fact projection, not another authority or an OWL reasoner.
The first implementation deliberately rebuilds one bounded submission inside
the canonical store's advisory-lock boundary. It favors a small, auditable
consistency protocol over speculative incremental queues and distributed leases.

Only a trusted application may construct this service. ``authorize_scope`` must
bind to independently verified permissions, never a scope supplied by a message.
The transaction-local RLS setting is defense in depth for application mistakes;
it does not turn a shared database login into safe arbitrary SQL access.
"""

from __future__ import annotations

from bisect import bisect_left
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from typing import Any, Callable, Iterator, Sequence
from uuid import UUID

from rdflib import Literal, OWL, RDF, URIRef

from .graph import _object
from .ontology import OntologyBundle, canonical_ttl
from .temporal import FactInput, FactVersion, Scope, _FactStore, _iri, canonical_json, iso, slot_change_times, utc


PROJECTOR_VERSION = "postgres-asserted-graph-v1"
SOURCE_BYTE_BUDGET = 20_000_000


class ProjectionError(RuntimeError):
    """A projection cannot safely satisfy the requested operation."""


class ProjectionMissing(ProjectionError):
    """No complete generation has been activated for this scope."""


class StaleProjection(ProjectionError):
    """The active graph does not match canonical history or the current contract."""


class ProjectionLimitExceeded(ProjectionError):
    """An explicit work or response budget would be exceeded."""


class ProjectionIntegrityError(ProjectionError):
    """Canonical or projected data violates the supported projection contract."""


def _rows(cursor: Any) -> list[dict[str, Any]]:
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _integer_bound(value: int, name: str, lower: int, upper: int) -> int:
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{name} must be an integer between {lower} and {upper}")
    return value


def _assert_nonoverlap(versions: Sequence[FactVersion]) -> None:
    """Reject intersections in BOTH time dimensions without testing every pair.

    Sweep recorded time; the active valid-time intervals must be disjoint. Ends
    precede starts at an equal instant, preserving half-open interval semantics.
    Binary search finds neighbors; bounded list insertion/removal is acceptable
    for this explicitly capped submission-sized implementation.
    """
    by_slot: dict[str, list[FactVersion]] = {}
    for version in versions:
        by_slot.setdefault(version.slot.key, []).append(version)
    for slot_versions in by_slot.values():
        by_id = {version.version_id: version for version in slot_versions}
        events = []
        for version in slot_versions:
            events.append((version.recorded_from, 1, version.version_id))
            if version.recorded_to is not None:
                events.append((version.recorded_to, 0, version.version_id))
        active: list[tuple[datetime, str]] = []
        for _, is_start, version_id in sorted(events):
            version = by_id[version_id]
            key = (version.valid_from, version_id)
            index = bisect_left(active, key)
            if not is_start:
                if index >= len(active) or active[index] != key:
                    raise ProjectionIntegrityError("Invalid canonical temporal sweep")
                active.pop(index)
                continue
            if index:
                previous = by_id[active[index - 1][1]]
                if previous.valid_to is None or previous.valid_to > version.valid_from:
                    raise ProjectionIntegrityError("Canonical versions overlap in both time dimensions")
            if index < len(active):
                following = by_id[active[index][1]]
                if version.valid_to is None or following.valid_from < version.valid_to:
                    raise ProjectionIntegrityError("Canonical versions overlap in both time dimensions")
            active.insert(index, key)


def projected_assertion(version: FactVersion) -> dict[str, Any]:
    """Preserve the canonical payload alongside its existing RDF term mapping."""
    term = _object(version)
    kind = "membership" if version.slot.predicate == str(RDF.type) else (
        "relationship" if version.slot.object_entity is not None else "literal"
    )
    if kind == "membership" and not isinstance(term, URIRef):
        raise ProjectionIntegrityError("Class membership requires an IRI target")
    if isinstance(term, Literal) and term.ill_typed:
        raise ProjectionIntegrityError("Canonical literal has an invalid RDF lexical form")
    return {
        "version_id": version.version_id,
        "assertion_id": f"urn:ontology-fusion:scope:{version.scope.key}:assertion:{version.version_id}",
        "slot_key": version.slot.key,
        "subject_iri": version.slot.subject,
        "predicate_iri": version.slot.predicate,
        "object_iri": version.slot.object_entity,
        "kind": kind,
        "value": version.value,
        "qualifiers": dict(version.slot.qualifiers),
        "literal_lexical": str(term) if isinstance(term, Literal) else None,
        "literal_datatype": str(term.datatype) if isinstance(term, Literal) and term.datatype else None,
        "literal_language": term.language if isinstance(term, Literal) else None,
        "valid_from": iso(version.valid_from),
        "valid_to": iso(version.valid_to) if version.valid_to else None,
        "recorded_from": iso(version.recorded_from),
        "recorded_to": iso(version.recorded_to) if version.recorded_to else None,
        "evidence": [asdict(item) for item in version.evidence],
        "ontology_version": version.ontology_version,
        "revision": version.revision,
        "derived_from": version.derived_from,
    }


class PostgreSQLGraphProjector:
    """Create and query complete graph generations for an authorized scope.

    Supply fresh psycopg connections with autocommit=False and a fixed trusted
    search_path. The connection factory must set a connection/network timeout.
    This class sets lock, statement and idle-in-transaction timeouts. Runtime
    roles need SELECT on canonical tables; graph writers additionally need
    INSERT on the graph tables and UPDATE on of_graph_active. Readers need only
    SELECT. No canonical writes or outbox acknowledgements occur here.
    """

    def __init__(
        self,
        connection_factory: Callable[[], Any],
        bundle: OntologyBundle,
        *,
        authorize_scope: Callable[[Scope], bool],
        max_versions: int = 10_000,
        statement_timeout_ms: int = 15_000,
        lock_timeout_ms: int = 3_000,
        include_future_closures: bool = True,
    ) -> None:
        if not callable(connection_factory) or not callable(authorize_scope):
            raise TypeError("A connection factory and independent scope authorizer are required")
        self._connect = connection_factory
        # Detach this projection contract from mutable caller-owned RDF/profile
        # objects, and detect a bundle edited after its digest was calculated.
        self.bundle = OntologyBundle(canonical_ttl(bundle.graph), bundle.profile.model_copy(deep=True))
        if self.bundle.sha256 != bundle.sha256:
            raise ValueError("Ontology bundle changed after its release digest was calculated")
        self.authorize_scope = authorize_scope
        self.include_future_closures = include_future_closures
        self.max_versions = _integer_bound(max_versions, "max_versions", 1, 100_000)
        self.statement_timeout_ms = _integer_bound(statement_timeout_ms, "statement_timeout_ms", 1, 120_000)
        self.lock_timeout_ms = _integer_bound(lock_timeout_ms, "lock_timeout_ms", 1, 30_000)
        self._relationship_predicates = frozenset(item.predicate for item in self.bundle.profile.relationships)
        self._classes = frozenset(str(item) for item in self.bundle.graph.subjects(RDF.type, OWL.Class))

    @contextmanager
    def _session(self, scope: Scope, *, write: bool) -> Iterator[Any]:
        if not isinstance(scope, Scope) or self.authorize_scope(scope) is not True:
            raise PermissionError("Scope is not authorized for this graph operation")
        connection = self._connect()
        cursor = None
        try:
            if getattr(connection, "autocommit", False):
                raise ValueError("Projection connections must have autocommit=False")
            cursor = connection.cursor()
            # A REPEATABLE READ snapshot can be established before a waiting
            # advisory-lock SELECT returns. Explicit READ COMMITTED avoids that
            # stale-snapshot trap; every source read follows lock acquisition.
            cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            cursor.execute("SELECT set_config('statement_timeout', %s, true)",
                           (str(self.statement_timeout_ms),))
            cursor.execute("SELECT set_config('lock_timeout', %s, true)",
                           (str(self.lock_timeout_ms),))
            cursor.execute("SELECT set_config('idle_in_transaction_session_timeout', %s, true)",
                           (str(max(self.statement_timeout_ms * 2, 10_000)),))
            cursor.execute("SELECT set_config('app.scope_key', %s, true)", (scope.key,))
            lock = "pg_advisory_xact_lock" if write else "pg_advisory_xact_lock_shared"
            cursor.execute(f"SELECT {lock}(hashtextextended(%s, 0))", (scope.key,))
            yield cursor
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()

    def _source(self, cursor: Any, scope: Scope) -> tuple[list[FactVersion], dict[str, int], str]:
        # Size/count checks run inside PostgreSQL before payloads cross the
        # connection. The later canonical-JSON check also caps serialization
        # overhead; a post-fetch cap alone would not protect application memory.
        cursor.execute(
            """SELECT count(*), COALESCE(sum(
                      octet_length(value_json) + octet_length(evidence_json)
                      + octet_length(ontology_version) + octet_length(slot_json)
                      + octet_length(version_id) + octet_length(scope_key) + octet_length(slot_key)
                      + octet_length(valid_from) + COALESCE(octet_length(valid_to), 0)
                      + octet_length(recorded_from) + COALESCE(octet_length(recorded_to), 0)
                      + COALESCE(octet_length(derived_from), 0) + 512), 0)
               FROM (SELECT v.*,s.slot_json
                     FROM of_versions v JOIN of_slots s
                       ON s.scope_key = v.scope_key AND s.slot_key = v.slot_key
                     WHERE v.scope_key = %s LIMIT %s) bounded_versions""",
            (scope.key, self.max_versions + 1),
        )
        version_count, version_bytes = cursor.fetchone()
        cursor.execute(
            """SELECT count(*), COALESCE(sum(
                      octet_length(slot_json) + octet_length(scope_key) + octet_length(slot_key)
                      + octet_length(tenant_id) + octet_length(knowledge_base_id)
                      + octet_length(submission_id) + octet_length(latest_recorded) + 1024), 0)
               FROM (SELECT * FROM of_slots
                     WHERE scope_key = %s LIMIT %s) bounded_slots""",
            (scope.key, self.max_versions + 1),
        )
        slot_count, slot_bytes = cursor.fetchone()
        if max(version_count, slot_count) > self.max_versions:
            raise ProjectionLimitExceeded("Canonical history exceeds projection count budget")
        if version_bytes + slot_bytes > SOURCE_BYTE_BUDGET:
            raise ProjectionLimitExceeded("Canonical history exceeds projection byte budget")
        cursor.execute(
            """SELECT scope_key, slot_key, tenant_id, knowledge_base_id, submission_id,
                      slot_json, revision, latest_recorded
               FROM of_slots WHERE scope_key = %s ORDER BY slot_key LIMIT %s""",
            (scope.key, self.max_versions + 1),
        )
        slots = _rows(cursor)
        if len(slots) > self.max_versions:
            raise ProjectionLimitExceeded("Canonical slot count exceeds projection budget")
        cursor.execute(
            """SELECT v.* FROM of_versions v
               WHERE v.scope_key = %s ORDER BY v.version_id LIMIT %s""",
            (scope.key, self.max_versions + 1),
        )
        rows = _rows(cursor)
        if len(rows) > self.max_versions:
            raise ProjectionLimitExceeded("Canonical history exceeds projection budget")
        try:
            for slot in slots:
                actual = Scope(slot["tenant_id"], slot["knowledge_base_id"], slot["submission_id"])
                if actual != scope or slot["scope_key"] != scope.key:
                    raise ProjectionIntegrityError("Canonical slot has inconsistent scope identity")
            slot_map = {slot["slot_key"]: slot for slot in slots}
            versions = [_FactStore._version(scope, {
                **row, "slot_json": slot_map[row["slot_key"]]["slot_json"],
            }) for row in rows]
            for row, version in zip(rows, versions):
                if row["scope_key"] != scope.key or row["slot_key"] != version.slot.key:
                    raise ProjectionIntegrityError("Canonical version has inconsistent slot identity")
                if str(UUID(version.version_id)) != version.version_id or version.revision < 1:
                    raise ProjectionIntegrityError("Canonical version identifier or revision is invalid")
                # Revalidate the immutable input contract at the database boundary.
                FactInput(version.slot, version.value, version.valid_from, version.valid_to,
                          version.evidence, version.ontology_version)
                if version.recorded_to is not None and version.recorded_to <= version.recorded_from:
                    raise ProjectionIntegrityError("Canonical recorded interval is empty")
            by_id = {version.version_id: version for version in versions}
            by_slot: dict[str, list[FactVersion]] = {}
            for version in versions:
                by_slot.setdefault(version.slot.key, []).append(version)
            if len(by_id) != len(versions):
                raise ProjectionIntegrityError("Canonical version identifiers are not unique")
            for version in versions:
                if version.derived_from:
                    parent = by_id.get(version.derived_from)
                    if (parent is None or parent.slot != version.slot
                            or parent.recorded_from >= version.recorded_from
                            or parent.recorded_to != version.recorded_from):
                        raise ProjectionIntegrityError("Canonical derivation does not identify its closed predecessor")
            revisions = {slot["slot_key"]: int(slot["revision"]) for slot in slots}
            for slot in slots:
                members = by_slot.get(slot["slot_key"], [])
                # A full retraction closes the reviewed version without introducing an asserted replacement.
                checkpoint = utc(slot["latest_recorded"])
                # Older backends can have a later standalone closure without a slot checkpoint.
                # It remains in the content digest and the projected historical intervals.
                changes = [instant for instant in slot_change_times(members) if instant <= checkpoint]
                revision_at = {instant: i for i, instant in enumerate(changes, 1)}
                if (not changes or revisions[slot["slot_key"]] != len(changes)
                        or checkpoint != changes[-1]
                        or any(item.revision != revision_at.get(item.recorded_from) for item in members)):
                    raise ProjectionIntegrityError("Canonical slot checkpoint disagrees with its history")
            _assert_nonoverlap(versions)
            encoded = canonical_json({"scope": asdict(scope), "slots": slots,
                                      "versions": [version.to_dict() for version in versions]}).encode()
        except (ValueError, TypeError, KeyError) as error:
            raise ProjectionIntegrityError("Canonical history cannot be safely projected") from error
        if len(encoded) > SOURCE_BYTE_BUDGET:
            raise ProjectionLimitExceeded("Canonical history exceeds projection byte budget")
        return versions, revisions, sha256(encoded).hexdigest()

    def _nodes(self, assertions: Sequence[dict[str, Any]]) -> dict[str, str]:
        entities = {item["subject_iri"] for item in assertions}
        classes = set()
        for item in assertions:
            if item["kind"] == "membership":
                if item["object_iri"] not in self._classes:
                    raise ProjectionIntegrityError("Membership target is absent from the pinned ontology")
                classes.add(item["object_iri"])
            elif item["kind"] == "relationship":
                entities.add(item["object_iri"])
        if entities & self._classes:
            raise ProjectionIntegrityError("Class IRIs cannot be projected as business entities")
        return {**dict.fromkeys(entities, "entity"), **dict.fromkeys(classes, "ontology_class")}

    @staticmethod
    def _verify_generation(cursor: Any, scope: Scope, generation_id: str, expected_versions: int) -> None:
        cursor.execute(
            "SELECT count(*) FROM of_graph_assertions WHERE scope_key = %s AND generation_id = %s",
            (scope.key, generation_id),
        )
        if cursor.fetchone()[0] != expected_versions:
            raise ProjectionIntegrityError("Stored graph generation is incomplete; operator repair is required")

    def rebuild(self, scope: Scope) -> dict[str, Any]:
        """Atomically create a complete immutable generation and activate it.

        A duplicate or out-of-order event only requests a rebuild of currently
        authoritative history. It never supplies values and never rewinds the
        graph. An exception rolls back rows and active-pointer changes together.
        """
        with self._session(scope, write=True) as cursor:
            versions, revisions, canonical_sha256 = self._source(cursor, scope)
            if any(item.ontology_version != self.bundle.profile.version for item in versions):
                raise ProjectionIntegrityError("This projector requires one explicitly pinned ontology release")
            manifest = {
                "canonical_sha256": canonical_sha256,
                "ontology_sha256": self.bundle.sha256,
                "projector_version": PROJECTOR_VERSION,
                "source_fact_versions": len(versions),
                "source_slot_revisions": revisions,
            }
            generation_id = sha256(canonical_json({"scope_key": scope.key, **manifest}).encode()).hexdigest()
            cursor.execute(
                "SELECT generation_id FROM of_graph_active WHERE scope_key = %s", (scope.key,)
            )
            current = cursor.fetchone()
            if current and current[0] == generation_id:
                self._verify_generation(cursor, scope, generation_id, len(versions))
                return {"generation_id": generation_id, **manifest, "replayed": True}
            assertions = [projected_assertion(item) for item in versions]
            nodes = self._nodes(assertions)
            cursor.execute(
                "SELECT generation_id FROM of_graph_generations WHERE scope_key = %s AND generation_id = %s",
                (scope.key, generation_id),
            )
            exists = cursor.fetchone() is not None
            if not exists:
                cursor.execute(
                    """INSERT INTO of_graph_generations
                       (scope_key, generation_id, canonical_sha256, ontology_sha256, projector_version,
                        source_fact_versions, source_slot_revisions)
                       VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)""",
                    (scope.key, generation_id, canonical_sha256, self.bundle.sha256, PROJECTOR_VERSION,
                     len(versions), canonical_json(revisions)),
                )
                for iri, kind in sorted(nodes.items()):
                    cursor.execute(
                        "INSERT INTO of_graph_nodes (scope_key, generation_id, iri, kind) VALUES (%s,%s,%s,%s)",
                        (scope.key, generation_id, iri, kind),
                    )
                for item in assertions:
                    self._insert_assertion(cursor, scope, generation_id, item)
            self._verify_generation(cursor, scope, generation_id, len(versions))
            cursor.execute(
                """INSERT INTO of_graph_active (scope_key, generation_id) VALUES (%s, %s)
                   ON CONFLICT (scope_key) DO UPDATE
                   SET generation_id = EXCLUDED.generation_id, activated_at = clock_timestamp()""",
                (scope.key, generation_id),
            )
            return {"generation_id": generation_id, **manifest, "replayed": exists}

    @staticmethod
    def _insert_assertion(cursor: Any, scope: Scope, generation_id: str, item: dict[str, Any]) -> None:
        cursor.execute(
            """INSERT INTO of_graph_assertions
               (scope_key,generation_id,version_id,assertion_id,slot_key,subject_iri,predicate_iri,
                object_iri,kind,value_json,qualifiers_json,literal_lexical,literal_datatype,literal_language,
                valid_from,valid_to,recorded_from,recorded_to,evidence_json,ontology_version,revision,derived_from)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,
                       %s,%s,%s,%s,%s::jsonb,%s,%s,%s)""",
            (scope.key, generation_id, item["version_id"], item["assertion_id"], item["slot_key"],
             item["subject_iri"], item["predicate_iri"], item["object_iri"], item["kind"],
             canonical_json(item["value"]), canonical_json(item["qualifiers"]), item["literal_lexical"],
             item["literal_datatype"], item["literal_language"], item["valid_from"], item["valid_to"],
             item["recorded_from"], item["recorded_to"], canonical_json(item["evidence"]),
             item["ontology_version"], item["revision"], item["derived_from"]),
        )

    def _active(self, cursor: Any, scope: Scope, *, allow_stale: bool) -> dict[str, Any]:
        if type(allow_stale) is not bool:
            raise ValueError("allow_stale must be a boolean")
        cursor.execute(
            """SELECT g.generation_id,g.canonical_sha256,g.ontology_sha256,g.projector_version,
                      g.source_fact_versions,g.source_slot_revisions
               FROM of_graph_active a JOIN of_graph_generations g
                 ON a.scope_key = g.scope_key AND a.generation_id = g.generation_id
               WHERE a.scope_key = %s""", (scope.key,)
        )
        rows = _rows(cursor)
        if not rows:
            raise ProjectionMissing("No graph generation is active for this authorized scope")
        manifest = rows[0]
        self._verify_generation(cursor, scope, manifest["generation_id"], manifest["source_fact_versions"])
        _, _, source_sha256 = self._source(cursor, scope)
        stale = (manifest["canonical_sha256"] != source_sha256
                 or manifest["ontology_sha256"] != self.bundle.sha256
                 or manifest["projector_version"] != PROJECTOR_VERSION)
        if stale and not allow_stale:
            raise StaleProjection("Active graph is stale; rebuild it or query canonical facts")
        return {**manifest, "stale": stale, "authority": "canonical-fact-projection",
                "entailment": "asserted-only", "identity_mode": "scope-local-no-merge"}

    def _assertion_result(self, row: dict[str, Any]) -> dict[str, Any]:
        result = {key: value for key, value in row.items() if key not in {"scope_key", "generation_id"}}
        for old, new in (("value_json", "value"), ("qualifiers_json", "qualifiers"), ("evidence_json", "evidence")):
            result[new] = result.pop(old)
        for name in ("valid_from", "valid_to", "recorded_from", "recorded_to"):
            result[name] = iso(result[name]) if result[name] is not None else None
        if not self.include_future_closures:
            # Both graph queries select only rows still open at the requested known_at.
            result["recorded_to"] = None
        return result

    def snapshot(
        self, scope: Scope, *, valid_at: datetime | str, known_at: datetime | str,
        subject: str | None = None, limit: int = 500, allow_stale: bool = False,
    ) -> dict[str, Any]:
        """Return a complete bounded assertion slice at both clocks or fail.

        Qualifiers and provenance remain on individual assertions even if a
        consumer later renders identical RDF triples only once. Historical
        knowledge questions still check freshness: a correction closes earlier
        recorded intervals in canonical rows that an older generation lacks.
        """
        valid, known = utc(valid_at), utc(known_at)
        _integer_bound(limit, "limit", 1, 5_000)
        if subject is not None:
            _iri(subject)
        with self._session(scope, write=False) as cursor:
            metadata = self._active(cursor, scope, allow_stale=allow_stale)
            condition = " AND subject_iri = %s" if subject is not None else ""
            params: list[Any] = [scope.key, metadata["generation_id"], valid, valid, known, known]
            if subject is not None:
                params.append(subject)
            params.append(limit + 1)
            cursor.execute(
                """SELECT * FROM of_graph_assertions
                   WHERE scope_key = %s AND generation_id = %s
                     AND valid_from <= %s AND (valid_to IS NULL OR %s < valid_to)
                     AND recorded_from <= %s AND (recorded_to IS NULL OR %s < recorded_to)"""
                + condition + " ORDER BY slot_key,version_id LIMIT %s", params,
            )
            rows = _rows(cursor)
            if len(rows) > limit:
                raise ProjectionLimitExceeded("Snapshot exceeds response budget; narrow the subject")
            return {**metadata, "valid_at": iso(valid), "known_at": iso(known), "complete": True,
                    "assertions": [self._assertion_result(row) for row in rows]}

    def neighbors(
        self, scope: Scope, *, start_iri: str, predicates: Sequence[str],
        valid_at: datetime | str, known_at: datetime | str,
        max_depth: int = 2, max_nodes: int = 200, max_edges: int = 500, allow_stale: bool = False,
    ) -> dict[str, Any]:
        """Bounded outgoing business traversal; no type/identity inference edges.

        Breadth-first expansion visits each business entity once. Depth is part
        of the query meaning. Node/edge budget exhaustion raises an error rather
        than returning an apparently complete partial graph. SQL parameters,
        a server-side predicate allowlist, temporal filters, scope keys and
        statement deadlines apply at every expansion step.
        """
        _iri(start_iri)
        valid, known = utc(valid_at), utc(known_at)
        _integer_bound(max_depth, "max_depth", 1, 3)
        _integer_bound(max_nodes, "max_nodes", 1, 1_000)
        _integer_bound(max_edges, "max_edges", 1, 5_000)
        if isinstance(predicates, (str, bytes)) or not 1 <= len(predicates) <= 32:
            raise ValueError("Supply 1-32 explicitly allowed relationship predicates")
        selected = sorted(set(predicates))
        for predicate in selected:
            _iri(predicate)
        if not set(selected) <= self._relationship_predicates:
            raise ValueError("Traversal predicate is outside the approved relationship allowlist")
        with self._session(scope, write=False) as cursor:
            metadata = self._active(cursor, scope, allow_stale=allow_stale)
            generation_id = metadata["generation_id"]
            cursor.execute(
                """SELECT version_id FROM of_graph_assertions
                   WHERE scope_key = %s AND generation_id = %s
                     AND (subject_iri = %s OR (object_iri = %s AND kind = 'relationship'))
                     AND valid_from <= %s AND (valid_to IS NULL OR %s < valid_to)
                     AND recorded_from <= %s AND (recorded_to IS NULL OR %s < recorded_to)
                   ORDER BY version_id LIMIT 1""",
                (scope.key, generation_id, start_iri, start_iri, valid, valid, known, known),
            )
            anchor = cursor.fetchone()
            node_support: dict[str, set[str]] = {start_iri: {anchor[0]}} if anchor else {}
            frontier = [start_iri] if anchor else []
            edges: list[dict[str, Any]] = []
            visited = set(frontier)
            for _ in range(max_depth):
                if not frontier:
                    break
                cursor.execute(
                    """SELECT * FROM of_graph_assertions
                       WHERE scope_key = %s AND generation_id = %s AND kind = 'relationship'
                         AND subject_iri = ANY(%s) AND predicate_iri = ANY(%s)
                         AND valid_from <= %s AND (valid_to IS NULL OR %s < valid_to)
                         AND recorded_from <= %s AND (recorded_to IS NULL OR %s < recorded_to)
                       ORDER BY subject_iri,predicate_iri,object_iri,version_id LIMIT %s""",
                    (scope.key, generation_id, frontier, selected, valid, valid, known, known,
                     max_edges - len(edges) + 1),
                )
                rows = _rows(cursor)
                if len(rows) + len(edges) > max_edges:
                    raise ProjectionLimitExceeded("Traversal exceeds edge budget")
                next_frontier = set()
                for row in rows:
                    edges.append(self._assertion_result(row))
                    for iri in (row["subject_iri"], row["object_iri"]):
                        node_support.setdefault(iri, set()).add(row["version_id"])
                    if row["object_iri"] not in visited:
                        next_frontier.add(row["object_iri"])
                if len(node_support) > max_nodes:
                    raise ProjectionLimitExceeded("Traversal exceeds node budget")
                visited.update(next_frontier)
                frontier = sorted(next_frontier)
            nodes = [{"iri": iri, "kind": "entity", "supporting_version_ids": sorted(support)}
                     for iri, support in sorted(node_support.items())]
            return {**metadata, "valid_at": iso(valid), "known_at": iso(known),
                    "start_iri": start_iri, "predicates": selected, "max_depth": max_depth,
                    "direction": "outgoing", "complete_within_depth": True, "nodes": nodes, "edges": edges}
