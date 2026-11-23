"""Scoped, optimistic, bitemporal canonical facts and transactional outbox.

The two clocks are explicit: valid time describes the business and recorded time
describes what the system knew. Both intervals are half open [start, end).
Only a trusted application service should call ``commit`` after authorization,
schema validation, evidence verification and human review where required.
"""

from __future__ import annotations

from collections.abc import Collection
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from threading import RLock
from typing import Any, Callable, Iterator, Mapping
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5


_ACTIVE_WRITE: ContextVar[tuple[Any, Any, str] | None] = ContextVar("ontology_fusion_active_write", default=None)


class TemporalConflict(ValueError):
    """A concurrent or out-of-order write cannot be applied safely."""


class IdempotencyConflict(TemporalConflict):
    """The command ID was already used for a different immutable payload."""


class EntityHistoryLimit(ValueError):
    """A complete entity read would exceed its row or byte budget."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamps must be timezone-aware ISO 8601 values")
    return value.astimezone(timezone.utc)


def iso(value: datetime | str) -> str:
    return utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _iri(value: str) -> str:
    if not isinstance(value, str) or not value or any(c.isspace() for c in value):
        raise ValueError("Entity and predicate identifiers must be absolute IRIs")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https", "urn"} or not (parsed.netloc or parsed.path):
        raise ValueError("Entity and predicate identifiers must be absolute IRIs")
    if any(c in value for c in '<>"{}|\\^`'):
        raise ValueError("IRI contains an invalid character")
    return value


@dataclass(frozen=True)
class Scope:
    tenant_id: str
    knowledge_base_id: str
    submission_id: str

    def __post_init__(self) -> None:
        for value in (self.tenant_id, self.knowledge_base_id, self.submission_id):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", value):
                raise ValueError("Scope IDs must be 1-128 safe identifier characters")

    @property
    def key(self) -> str:
        return sha256(canonical_json(asdict(self)).encode()).hexdigest()


@dataclass(frozen=True)
class FactSlot:
    subject: str
    predicate: str
    qualifiers: Mapping[str, Any] = field(default_factory=dict)
    object_entity: str | None = None

    def __post_init__(self) -> None:
        _iri(self.subject)
        _iri(self.predicate)
        if self.object_entity is not None:
            _iri(self.object_entity)
        if not all(isinstance(k, str) and k for k in self.qualifiers):
            raise ValueError("Qualifier keys must be nonempty strings")
        # Detach the caller's mutable dictionary from the slot descriptor.
        object.__setattr__(self, "qualifiers", json.loads(canonical_json(dict(self.qualifiers))))

    def to_dict(self) -> dict[str, Any]:
        return {"subject": self.subject, "predicate": self.predicate,
                "qualifiers": dict(self.qualifiers), "object_entity": self.object_entity}

    @property
    def key(self) -> str:
        return sha256(canonical_json(self.to_dict()).encode()).hexdigest()


@dataclass(frozen=True)
class Evidence:
    source_id: str
    locator: str
    quote: str
    sha256: str
    source_kind: str = "document"

    def __post_init__(self) -> None:
        if not self.source_id or not self.locator or not self.quote:
            raise ValueError("Evidence needs source ID, locator and quote")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("Evidence SHA-256 must identify the source bytes")
        if self.source_kind not in {"document", "fabric", "work_iq", "web", "human"}:
            raise ValueError("Unsupported evidence source kind")


@dataclass(frozen=True)
class FactInput:
    slot: FactSlot
    value: Any
    valid_from: datetime | str
    valid_to: datetime | str | None = None
    evidence: tuple[Evidence, ...] = ()
    ontology_version: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "valid_from", utc(self.valid_from))
        if self.valid_to is not None:
            object.__setattr__(self, "valid_to", utc(self.valid_to))
            if self.valid_to <= self.valid_from:
                raise ValueError("valid_to must be strictly later than valid_from")
        object.__setattr__(self, "value", json.loads(canonical_json(self.value)))
        object.__setattr__(self, "evidence", tuple(self.evidence))
        if self.slot.object_entity is not None and self.value not in (None, self.slot.object_entity):
            raise ValueError("A relationship slot uses its object_entity as the value")
        if not self.evidence or not all(isinstance(e, Evidence) for e in self.evidence):
            raise ValueError("Canonical facts require typed source evidence")
        if not self.ontology_version:
            raise ValueError("Canonical facts must name the approved ontology release")

    def to_dict(self) -> dict[str, Any]:
        return {"slot": self.slot.to_dict(), "value": self.value,
                "valid_from": iso(self.valid_from), "valid_to": iso(self.valid_to) if self.valid_to else None,
                "evidence": [asdict(e) for e in self.evidence], "ontology_version": self.ontology_version}


@dataclass(frozen=True)
class FactVersion:
    version_id: str
    scope: Scope
    slot: FactSlot
    value: Any
    valid_from: datetime
    valid_to: datetime | None
    recorded_from: datetime
    recorded_to: datetime | None
    evidence: tuple[Evidence, ...]
    ontology_version: str
    revision: int
    derived_from: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        for name in ("valid_from", "valid_to", "recorded_from", "recorded_to"):
            result[name] = iso(getattr(self, name)) if getattr(self, name) else None
        return result


def slot_change_times(versions: Collection[FactVersion]) -> list[datetime]:
    """Each scoped slot commit has one distinct recorded instant, including close-only retractions."""
    return sorted({instant for fact in versions for instant in (fact.recorded_from, fact.recorded_to)
                   if instant is not None})


def _retraction_interval(row, valid_from: str | None, valid_to: str | None):
    start = iso(valid_from) if valid_from is not None else row["valid_from"]
    end = iso(valid_to) if valid_to is not None else row["valid_to"]
    if (start < row["valid_from"] or (end is not None and end <= start)
            or (row["valid_to"] is not None and (end is None or end > row["valid_to"]))):
        raise ValueError("Retraction must lie inside the selected version's valid interval")
    return start, end


@dataclass(frozen=True)
class CommitResult:
    revision: int
    version_ids: tuple[str, ...]
    event_id: str
    replayed: bool = False


SQLITE_SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS of_slots (
 scope_key TEXT NOT NULL, slot_key TEXT NOT NULL, tenant_id TEXT NOT NULL,
 knowledge_base_id TEXT NOT NULL, submission_id TEXT NOT NULL,
 slot_json TEXT NOT NULL, revision INTEGER NOT NULL, latest_recorded TEXT NOT NULL,
 PRIMARY KEY(scope_key, slot_key));
CREATE TABLE IF NOT EXISTS of_versions (
 version_id TEXT PRIMARY KEY, scope_key TEXT NOT NULL, slot_key TEXT NOT NULL,
 value_json TEXT NOT NULL, valid_from TEXT NOT NULL, valid_to TEXT,
 recorded_from TEXT NOT NULL, recorded_to TEXT, evidence_json TEXT NOT NULL,
 ontology_version TEXT NOT NULL, revision INTEGER NOT NULL, derived_from TEXT,
 FOREIGN KEY(scope_key, slot_key) REFERENCES of_slots(scope_key, slot_key),
 CHECK(valid_to IS NULL OR valid_from < valid_to),
 CHECK(recorded_to IS NULL OR recorded_from < recorded_to));
CREATE INDEX IF NOT EXISTS ix_of_versions_asof ON of_versions(scope_key, slot_key, recorded_to, valid_from);
CREATE TABLE IF NOT EXISTS of_commands (
 scope_key TEXT NOT NULL, command_id TEXT NOT NULL, payload_hash TEXT NOT NULL,
 result_json TEXT NOT NULL, PRIMARY KEY(scope_key, command_id));
CREATE TABLE IF NOT EXISTS of_outbox (
 event_id TEXT PRIMARY KEY, scope_key TEXT NOT NULL, payload_json TEXT NOT NULL,
 created_at TEXT NOT NULL, delivered_at TEXT);
CREATE INDEX IF NOT EXISTS ix_of_outbox_pending ON of_outbox(scope_key, delivered_at, created_at);
"""


def _rows(cursor: Any) -> list[dict[str, Any]]:
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


class _FactStore:
    """Shared parameterized DML; backends differ only in sessions and table prefix."""

    prefix = ""
    _slot_json_field = "json_extract(s.slot_json, '$.{}')"
    _text_bytes = "length(CAST({} AS BLOB))"
    _valid_interval = "v.valid_from<=? AND (v.valid_to IS NULL OR ?<v.valid_to)"
    _snapshot = _valid_interval + " AND v.recorded_from<=? AND (v.recorded_to IS NULL OR ?<v.recorded_to)"

    @contextmanager
    def _session(self, *, write: bool = False, scope: Scope | None = None) -> Iterator[Any]:
        raise NotImplementedError
        yield  # pragma: no cover

    def _table(self, suffix: str) -> str:
        return f"{self.prefix}of_{suffix}"

    @contextmanager
    def _write_session(self, scope: Scope) -> Iterator[Any]:
        active = _ACTIVE_WRITE.get()
        if active is not None:
            store, cursor, scope_key = active
            if store is not self or scope_key != scope.key:
                raise ValueError("An atomic batch cannot cross store or scope boundaries")
            yield cursor
        else:
            with self._session(write=True, scope=scope) as cursor:
                yield cursor

    def commit_many(self, scope: Scope, facts: list[FactInput], *, recorded_at: datetime | str,
                    command_id: str, expected_revisions: list[int]) -> list[CommitResult]:
        """Approve one extraction as an all-or-nothing canonical transaction.

        The batch command hash binds fact count, order, scope, ontology releases,
        evidence, values, expected revisions and both clocks. A partial failure
        leaves no facts, revisions, child commands or outbox records behind.
        Each slot appears at most once; use a separate reviewed command for a
        second business interval of the same slot.
        """
        if not facts or len(facts) > 5000 or len(facts) != len(expected_revisions):
            raise ValueError("Batch needs 1-5000 facts and one expected revision per fact")
        if len({fact.slot.key for fact in facts}) != len(facts):
            raise ValueError("An atomic batch must have distinct fact slots")
        if not isinstance(command_id, str) or not 1 <= len(command_id) <= 128:
            raise ValueError("command_id must be 1-128 characters")
        if _ACTIVE_WRITE.get() is not None:
            raise ValueError("Nested atomic batches are not supported")
        payload = {"scope": asdict(scope), "facts": [f.to_dict() for f in facts],
                   "recorded_at": iso(recorded_at), "expected_revisions": expected_revisions}
        # Freeze the caller's batch before computing its identity and executing.
        snapshot = json.loads(canonical_json(payload))
        payload_hash = sha256(canonical_json(snapshot).encode()).hexdigest()
        with self._session(write=True, scope=scope) as cursor:
            previous = cursor.execute(
                f"SELECT payload_hash, result_json FROM {self._table('commands')} WHERE scope_key=? AND command_id=?",
                (scope.key, command_id)).fetchone()
            if previous:
                if previous[0] != payload_hash:
                    raise IdempotencyConflict("Batch command ID is already bound to a different payload")
                return [CommitResult(r["revision"], tuple(r["version_ids"]), r["event_id"], True)
                        for r in json.loads(previous[1])["batch_results"]]
            token = _ACTIVE_WRITE.set((self, cursor, scope.key))
            try:
                results = []
                for index, item in enumerate(snapshot["facts"]):
                    fact = FactInput(FactSlot(**item["slot"]), item["value"], item["valid_from"], item["valid_to"],
                                     tuple(Evidence(**e) for e in item["evidence"]), item["ontology_version"])
                    child_id = "batch:" + sha256(canonical_json([command_id, index]).encode()).hexdigest()
                    results.append(self.commit(scope, fact, recorded_at=snapshot["recorded_at"], command_id=child_id,
                                               expected_revision=snapshot["expected_revisions"][index]))
                cursor.execute(f"INSERT INTO {self._table('commands')} (scope_key,command_id,payload_hash,result_json) VALUES (?,?,?,?)",
                               (scope.key, command_id, payload_hash, canonical_json({"batch_results": [asdict(r) for r in results]})))
                return results
            finally:
                _ACTIVE_WRITE.reset(token)

    def revision(self, scope: Scope, slot: FactSlot) -> int:
        with self._session(scope=scope) as cursor:
            row = cursor.execute(f"SELECT revision FROM {self._table('slots')} WHERE scope_key=? AND slot_key=?",
                                 (scope.key, slot.key)).fetchone()
            return int(row[0]) if row else 0

    def _version_row(self, cursor, scope: Scope, version_id: str):
        rows = _rows(cursor.execute(
            f"""SELECT v.*,s.slot_json,s.revision AS slot_revision,s.latest_recorded
                FROM {self._table('versions')} v JOIN {self._table('slots')} s
                ON s.scope_key=v.scope_key AND s.slot_key=v.slot_key WHERE v.scope_key=? AND v.version_id=?""",
            (scope.key, version_id)))
        if not rows:
            raise FileNotFoundError("Fact version was not found in this submission")
        return rows[0]

    def _retraction_target(self, cursor, scope: Scope, version_id: str):
        row = self._version_row(cursor, scope, version_id)
        if row["recorded_to"] is not None:
            raise TemporalConflict("The target fact version has already closed")
        version_sha = sha256(canonical_json(self._version(scope, row).to_dict()).encode()).hexdigest()
        target = {"version_id": version_id, "version_sha256": version_sha, "slot_key": row["slot_key"],
                  "expected_revision": int(row["slot_revision"]), "ontology_version": row["ontology_version"]}
        return row, target

    def reviewed_fact(self, scope: Scope, target: dict) -> dict:
        """Reconstruct the precise fact as pinned when the target was still open."""
        with self._session(scope=scope) as cursor:
            row = self._version_row(cursor, scope, target["version_id"])
        fact = replace(self._version(scope, row), recorded_to=None).to_dict()
        if sha256(canonical_json(fact).encode()).hexdigest() != target["version_sha256"]:
            raise TemporalConflict("The fact no longer matches the reviewed target digest")
        return fact

    def plan_retraction(self, scope: Scope, version_id: str, *, valid_from: str | None,
                        valid_to: str | None) -> dict:
        with self._session(scope=scope) as cursor:
            row, target = self._retraction_target(cursor, scope, version_id)
            start, end = _retraction_interval(row, valid_from, valid_to)
            return {**target, "valid_from": start, "valid_to": end}

    def retraction_decision(self, scope: Scope, proposal_sha256: str):
        with self._session(scope=scope) as cursor:
            row = cursor.execute(f"SELECT result_json FROM {self._table('commands')} WHERE scope_key=? AND command_id=?",
                                 (scope.key, "retract:" + proposal_sha256)).fetchone()
            return json.loads(row[0])["receipt"] if row else None

    def review_retraction(self, scope: Scope, proposal: dict, *, decision: str, rationale: str, reviewer: str,
                          serving_ontology_sha256: str, clock: Callable[[], datetime | str]) -> dict:
        """Record one immutable decision and, on approval, close only its reviewed target interval."""
        proposal_sha = sha256(canonical_json(proposal).encode()).hexdigest()
        if (decision not in {"approve", "reject"} or not reviewer.strip() or not rationale.strip()
                or not proposal["reason"].strip() or proposal["scope"] != asdict(scope)):
            raise ValueError("Invalid scoped retraction decision")
        command = "retract:" + proposal_sha
        review = {"proposal_sha256": proposal_sha, "decision": decision, "rationale": rationale, "reviewer": reviewer}
        payload_hash = sha256(canonical_json(review).encode()).hexdigest()
        with self._session(scope=scope, write=True) as cursor:
            previous = cursor.execute(
                f"SELECT payload_hash,result_json FROM {self._table('commands')} WHERE scope_key=? AND command_id=?",
                (scope.key, command)).fetchone()
            if previous:
                if previous[0] != payload_hash:
                    raise IdempotencyConflict("This proposal already has a different decision")
                return json.loads(previous[1])["receipt"]
            if proposal["ontology_sha256"] != serving_ontology_sha256:
                raise TemporalConflict("The serving ontology has changed since this retraction was proposed")
            recorded = iso(clock())
            target = proposal["target"]
            version_id = target["version_id"]
            receipt = {"status": "rejected", "proposal_sha256": proposal_sha, "version_id": version_id,
                       "recorded_at": recorded, "revision": None, "retained_version_ids": [], "event_id": None,
                       "reviewer": reviewer, "rationale": rationale}
            if decision == "approve":
                row, actual = self._retraction_target(cursor, scope, version_id)
                if any(target.get(key) != value for key, value in actual.items()) or recorded <= row["latest_recorded"]:
                    raise TemporalConflict("The reviewed target or slot revision changed, or the clock has not advanced")
                start, end = _retraction_interval(row, target["valid_from"], target["valid_to"])
                slot_key, revision = actual["slot_key"], actual["expected_revision"] + 1
                cursor.execute(f"UPDATE {self._table('versions')} SET recorded_to=? WHERE scope_key=? AND version_id=?",
                               (recorded, scope.key, version_id))
                cursor.execute(f"UPDATE {self._table('slots')} SET revision=?,latest_recorded=? WHERE scope_key=? AND slot_key=?",
                               (revision, recorded, scope.key, slot_key))
                retained = []
                intervals = []
                if row["valid_from"] < start:
                    intervals.append(("left", row["valid_from"], start))
                if end is not None and (row["valid_to"] is None or end < row["valid_to"]):
                    intervals.append(("right", end, row["valid_to"]))
                for side, left, right in intervals:
                    child_id = str(uuid5(NAMESPACE_URL, canonical_json([scope.key, command, side])))
                    cursor.execute(f"""INSERT INTO {self._table('versions')}
                        (version_id,scope_key,slot_key,value_json,valid_from,valid_to,recorded_from,recorded_to,
                         evidence_json,ontology_version,revision,derived_from) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (child_id, scope.key, slot_key, row["value_json"], left, right, recorded, None,
                         row["evidence_json"], row["ontology_version"], revision, version_id))
                    retained.append(child_id)
                event_id = str(uuid5(NAMESPACE_URL, canonical_json([scope.key, command, "event"])))
                event = {"type": "FactRetracted", "scope": asdict(scope), "slot_key": slot_key, "revision": revision,
                         "closed_version_ids": [version_id], "created_version_ids": retained}
                cursor.execute(f"INSERT INTO {self._table('outbox')} (event_id,scope_key,payload_json,created_at,delivered_at) VALUES (?,?,?,?,?)",
                               (event_id, scope.key, canonical_json(event), recorded, None))
                receipt.update(status="retracted", revision=revision, retained_version_ids=retained, event_id=event_id)
            audit = {"proposal": proposal, "review": review, "receipt": receipt}
            cursor.execute(f"INSERT INTO {self._table('commands')} (scope_key,command_id,payload_hash,result_json) VALUES (?,?,?,?)",
                           (scope.key, command, payload_hash, canonical_json(audit)))
            return receipt

    def commit(self, scope: Scope, fact: FactInput, *, recorded_at: datetime | str,
               command_id: str, expected_revision: int) -> CommitResult:
        """Atomically replace a valid-time slice and append an outbox event.

        ``recorded_at`` is supplied by the trusted server clock, never a caller's
        HTTP field. Replay uses the original timestamp and exact same payload.
        A retry with the same command but changed content fails explicitly.
        """
        if not isinstance(command_id, str) or not 1 <= len(command_id) <= 128:
            raise ValueError("command_id must be 1-128 characters")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise ValueError("expected_revision must be a nonnegative integer")
        # One private snapshot feeds both the request digest and every DML value.
        # Caller mutations cannot change content between hashing and persistence.
        snapshot = json.loads(canonical_json(fact.to_dict()))
        fact = FactInput(FactSlot(**snapshot["slot"]), snapshot["value"], snapshot["valid_from"],
                         snapshot["valid_to"], tuple(Evidence(**e) for e in snapshot["evidence"]),
                         snapshot["ontology_version"])
        recorded = iso(recorded_at)
        payload = {"scope": asdict(scope), "fact": fact.to_dict(), "recorded_at": recorded,
                   "expected_revision": expected_revision}
        payload_hash = sha256(canonical_json(payload).encode()).hexdigest()
        key, slot_key = scope.key, fact.slot.key
        with self._write_session(scope) as cursor:
            previous = cursor.execute(
                f"SELECT payload_hash, result_json FROM {self._table('commands')} WHERE scope_key=? AND command_id=?",
                (key, command_id)).fetchone()
            if previous:
                if previous[0] != payload_hash:
                    raise IdempotencyConflict("Command ID is already bound to a different payload")
                result = json.loads(previous[1])
                return CommitResult(result["revision"], tuple(result["version_ids"]), result["event_id"], True)
            state = cursor.execute(
                f"SELECT revision, latest_recorded FROM {self._table('slots')} WHERE scope_key=? AND slot_key=?",
                (key, slot_key)).fetchone()
            current_revision = int(state[0]) if state else 0
            if current_revision != expected_revision:
                raise TemporalConflict(f"Expected revision {expected_revision}; current revision is {current_revision}")
            if state and recorded <= state[1]:
                raise TemporalConflict("recorded_at must be strictly later than the slot's last commit")
            revision = current_revision + 1
            if state:
                cursor.execute(f"UPDATE {self._table('slots')} SET revision=?, latest_recorded=? WHERE scope_key=? AND slot_key=?",
                               (revision, recorded, key, slot_key))
            else:
                cursor.execute(f"INSERT INTO {self._table('slots')} (scope_key,slot_key,tenant_id,knowledge_base_id,submission_id,slot_json,revision,latest_recorded) VALUES (?,?,?,?,?,?,?,?)",
                               (key, slot_key, scope.tenant_id, scope.knowledge_base_id, scope.submission_id,
                                canonical_json(fact.slot.to_dict()), revision, recorded))
            start = iso(fact.valid_from)
            end = iso(fact.valid_to) if fact.valid_to else None
            current = _rows(cursor.execute(
                f"SELECT * FROM {self._table('versions')} WHERE scope_key=? AND slot_key=? AND recorded_to IS NULL",
                (key, slot_key)))
            created: list[str] = []
            closed: list[str] = []

            def insert(value: Any, valid_from: str, valid_to: str | None, evidence: str,
                       ontology_version: str, suffix: str, derived_from: str | None = None) -> None:
                version_id = str(uuid5(NAMESPACE_URL, canonical_json([key, command_id, suffix])))
                cursor.execute(f"INSERT INTO {self._table('versions')} (version_id,scope_key,slot_key,value_json,valid_from,valid_to,recorded_from,recorded_to,evidence_json,ontology_version,revision,derived_from) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                               (version_id, key, slot_key, canonical_json(value), valid_from, valid_to,
                                recorded, None, evidence, ontology_version, revision, derived_from))
                created.append(version_id)

            for row in current:
                # Two half-open intervals overlap iff each starts before the other's end.
                if (row["valid_to"] is not None and row["valid_to"] <= start) or (end is not None and end <= row["valid_from"]):
                    continue
                cursor.execute(f"UPDATE {self._table('versions')} SET recorded_to=? WHERE version_id=? AND scope_key=? AND recorded_to IS NULL",
                               (recorded, row["version_id"], key))
                closed.append(row["version_id"])
                if row["valid_from"] < start:
                    insert(json.loads(row["value_json"]), row["valid_from"], start, row["evidence_json"],
                           row["ontology_version"], row["version_id"] + ":left", row["version_id"])
                if end is not None and (row["valid_to"] is None or end < row["valid_to"]):
                    insert(json.loads(row["value_json"]), end, row["valid_to"], row["evidence_json"],
                           row["ontology_version"], row["version_id"] + ":right", row["version_id"])
            insert(fact.value, start, end, canonical_json([asdict(e) for e in fact.evidence]),
                   fact.ontology_version, "replacement")
            event_id = str(uuid5(NAMESPACE_URL, canonical_json([key, command_id, "event"])))
            event = {"type": "FactCommitted", "scope": asdict(scope), "slot_key": slot_key,
                     "revision": revision, "created_version_ids": created, "closed_version_ids": closed}
            cursor.execute(f"INSERT INTO {self._table('outbox')} (event_id,scope_key,payload_json,created_at,delivered_at) VALUES (?,?,?,?,?)",
                           (event_id, key, canonical_json(event), recorded, None))
            result = {"revision": revision, "version_ids": created, "event_id": event_id}
            cursor.execute(f"INSERT INTO {self._table('commands')} (scope_key,command_id,payload_hash,result_json) VALUES (?,?,?,?)",
                           (key, command_id, payload_hash, canonical_json(result)))
            return CommitResult(revision, tuple(created), event_id)

    @staticmethod
    def _version(scope: Scope, row: Mapping[str, Any]) -> FactVersion:
        return FactVersion(
            version_id=row["version_id"], scope=scope, slot=FactSlot(**json.loads(row["slot_json"])),
            value=json.loads(row["value_json"]), valid_from=utc(row["valid_from"]),
            valid_to=utc(row["valid_to"]) if row["valid_to"] else None,
            recorded_from=utc(row["recorded_from"]), recorded_to=utc(row["recorded_to"]) if row["recorded_to"] else None,
            evidence=tuple(Evidence(**e) for e in json.loads(row["evidence_json"])),
            ontology_version=row["ontology_version"], revision=int(row["revision"]), derived_from=row["derived_from"])

    def history(self, scope: Scope, slot: FactSlot | None = None) -> list[FactVersion]:
        conditions = "v.scope_key=?"
        params = [scope.key]
        if slot:
            conditions += " AND v.slot_key=?"
            params.append(slot.key)
        with self._session(scope=scope) as cursor:
            result = _rows(cursor.execute(
                f"SELECT v.*,s.slot_json FROM {self._table('versions')} v JOIN {self._table('slots')} s ON s.scope_key=v.scope_key AND s.slot_key=v.slot_key WHERE {conditions} ORDER BY v.recorded_from,v.valid_from,v.version_id",
                params))
            return [self._version(scope, row) for row in result]

    def as_of(self, scope: Scope, *, valid_at: datetime | str, known_at: datetime | str,
              subject: str | None = None) -> list[FactVersion]:
        valid, known = iso(valid_at), iso(known_at)
        with self._session(scope=scope) as cursor:
            result = _rows(cursor.execute(
                f"SELECT v.*,s.slot_json FROM {self._table('versions')} v JOIN {self._table('slots')} s ON s.scope_key=v.scope_key AND s.slot_key=v.slot_key WHERE v.scope_key=? AND v.valid_from<=? AND (v.valid_to IS NULL OR ?<v.valid_to) AND v.recorded_from<=? AND (v.recorded_to IS NULL OR ?<v.recorded_to) ORDER BY v.slot_key",
                (scope.key, valid, valid, known, known)))
            versions = [self._version(scope, row) for row in result]
            # A point-in-time response must not disclose a correction or retraction
            # recorded after the caller's selected historical knowledge boundary.
            return [replace(v, recorded_to=None) if v.recorded_to is not None else v
                    for v in versions if subject is None or v.slot.subject == subject]

    def entity_versions(self, scope: Scope, subject: str, *, known_at: str, valid_at: str | None = None,
                        compare_with: tuple[str, str] | None = None, predicate: str | None = None,
                        limit: int = 100) -> list[FactVersion]:
        """A bounded timeline, or the union of versions visible at two (valid, known) coordinates."""
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("Entity result limit must be between 1 and 200")
        conditions = ["v.scope_key=?", self._slot_json_field.format("subject") + "=?"]
        params = [scope.key, _iri(subject)]
        if predicate is not None:
            conditions.append(self._slot_json_field.format("predicate") + "=?")
            params.append(_iri(predicate))
        if compare_with is None:
            conditions.append("v.recorded_from<=?")
            params.append(iso(known_at))
            if valid_at is not None:
                conditions.append(self._valid_interval)
                params.extend([iso(valid_at)] * 2)
        else:
            if valid_at is None:
                raise ValueError("A comparison requires both valid-time coordinates")
            conditions.append(f"(({self._snapshot}) OR ({self._snapshot}))")
            for valid, known in ((valid_at, known_at), compare_with):
                params.extend([iso(valid)] * 2 + [iso(known)] * 2)

        # One slot can have a distinct row at each coordinate. The result must
        # be complete: truncating either side could misclassify a removal.
        max_versions = limit * 2 if compare_with else limit
        return self._bounded_versions(scope, conditions, params, max_versions, limit)

    def as_of_predicates(self, scope: Scope, *, valid_at: datetime | str, known_at: datetime | str,
                         predicates: Collection[str]) -> list[FactVersion]:
        """Read a complete scoped snapshot for 1–32 predicates (200 versions, 512 KiB of stored payload)."""
        if isinstance(predicates, str) or not 1 <= len(predicates) <= 32:
            raise ValueError("Select 1 to 32 predicate IRIs")
        selected = sorted({_iri(item) for item in predicates})
        if len(selected) != len(predicates) or any(len(item) > 2048 for item in selected):
            raise ValueError("Select distinct predicate IRIs of up to 2048 characters")
        placeholders = ",".join("?" for _ in selected)
        conditions = ["v.scope_key=?", self._slot_json_field.format("predicate") + f" IN ({placeholders})",
                      self._snapshot]
        valid, known = iso(valid_at), iso(known_at)
        params = [scope.key, *selected, valid, valid, known, known]
        versions = self._bounded_versions(scope, conditions, params, 200, 200)
        # Each selected version was still open at this recorded-time coordinate.
        return [replace(v, recorded_to=None) if v.recorded_to is not None else v for v in versions]

    def _bounded_versions(self, scope: Scope, conditions: list[str], params: list[str],
                          max_versions: int, max_slots: int) -> list[FactVersion]:
        joined = (f"FROM {self._table('versions')} v JOIN {self._table('slots')} s "
                  "ON s.scope_key=v.scope_key AND s.slot_key=v.slot_key")
        top = f"TOP ({max_versions + 1}) " if self.prefix else ""
        tail = "" if self.prefix else f" LIMIT {max_versions + 1}"
        size = " + ".join(self._text_bytes.format(column) for column in (
            "s.slot_json", "v.value_json", "v.evidence_json", "v.ontology_version",
        ))
        with self._session(scope=scope) as cursor:
            candidates = cursor.execute(
                f"SELECT {top}v.version_id,v.slot_key,{size} {joined} WHERE {' AND '.join(conditions)}{tail}",
                params).fetchall()
            if (len(candidates) > max_versions or len({r[1] for r in candidates}) > max_slots
                    or sum(r[2] for r in candidates) > 512 * 1024):
                raise EntityHistoryLimit("Narrow the predicate or time selection to fit the row and payload limits.")
            if not candidates:
                return []
            # IDs and payload sizes were read under the same scoped lock.
            placeholders = ",".join("?" for _ in candidates)
            rows = _rows(cursor.execute(
                f"SELECT v.*,s.slot_json {joined} WHERE v.scope_key=? AND v.version_id IN ({placeholders}) "
                "ORDER BY v.recorded_from,v.valid_from,v.version_id", [scope.key, *(r[0] for r in candidates)]))
            return [self._version(scope, row) for row in rows]

    def pending_outbox(self, scope: Scope, *, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000:
            raise ValueError("Outbox limit must be between 1 and 1000")
        # Both backends bound materialized rows at the SQL layer.
        top = f"TOP ({int(limit)}) " if self.prefix else ""
        tail = "" if self.prefix else f" LIMIT {int(limit)}"
        with self._session(scope=scope) as cursor:
            rows = _rows(cursor.execute(
                f"SELECT {top}event_id,payload_json,created_at FROM {self._table('outbox')} WHERE scope_key=? AND delivered_at IS NULL ORDER BY created_at,event_id{tail}", (scope.key,)))
            return [{"event_id": row["event_id"], "payload": json.loads(row["payload_json"]), "created_at": row["created_at"]} for row in rows]

    def mark_delivered(self, scope: Scope, event_id: str, *, delivered_at: datetime | str | None = None) -> bool:
        """Acknowledge only AFTER a projection is durable; consumers are idempotent.

        Delivery is at-least-once. An unacknowledged message remains available
        after crashes. Multiple workers can see it; no exactly-once claim.
        """
        timestamp = iso(delivered_at or datetime.now(timezone.utc))
        with self._session(write=True, scope=scope) as cursor:
            result = cursor.execute(f"UPDATE {self._table('outbox')} SET delivered_at=? WHERE scope_key=? AND event_id=? AND delivered_at IS NULL",
                                    (timestamp, scope.key, event_id))
            return result.rowcount == 1


class SQLiteFactStore(_FactStore):
    """Local executable reference; not a multi-host production database."""

    def __init__(self, path: str | Path = ":memory:"):
        self._lock = RLock()
        self._connection = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False, timeout=10)
        self._connection.execute("PRAGMA busy_timeout=10000")
        self._connection.executescript(SQLITE_SCHEMA)

    @contextmanager
    def _session(self, *, write: bool = False, scope: Scope | None = None) -> Iterator[Any]:
        with self._lock:
            cursor = self._connection.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield cursor
                self._connection.commit()
            except BaseException:
                self._connection.rollback()
                raise
            finally:
                cursor.close()

    def close(self) -> None:
        with self._lock:
            self._connection.close()


class AzureSQLFactStore(_FactStore):
    """Legacy Azure SQL adapter retained for direct callers and regression coverage.

    Apply ``sql/001_canonical_facts.sql`` once using an application migration
    identity. Runtime identity only needs DML and sp_getapplock execution.
    Use Entra/managed-identity authentication in the connection factory.
    Connection factories MUST return autocommit=False connections. Application
    locks serialize writes within a submission, preserving interval invariants
    when two application replicas commit concurrently. Reads use a consistent
    single statement; history is never reconstructed from an eventually
    consistent graph/search projection.
    """

    prefix = "dbo."
    _slot_json_field = "JSON_VALUE(s.slot_json, '$.{}') COLLATE Latin1_General_100_BIN2"
    _text_bytes = "DATALENGTH({})"

    def __init__(self, connection_factory: Callable[[], Any]):
        self._connect = connection_factory

    @contextmanager
    def _session(self, *, write: bool = False, scope: Scope | None = None) -> Iterator[Any]:
        connection = self._connect()
        cursor = None
        try:
            if getattr(connection, "autocommit", False):
                raise ValueError("Azure SQL connection must have autocommit=False")
            cursor = connection.cursor()
            cursor.execute("SET NOCOUNT ON; SET XACT_ABORT ON;")
            if write and scope is None:
                raise ValueError("A write session requires a scope")
            if scope is not None:
                # Begin explicitly: sp_getapplock requires a transaction-owned lock.
                # Shared read locks also make a scoped history read consistent
                # when the operator has disabled READ_COMMITTED_SNAPSHOT.
                cursor.execute("IF @@TRANCOUNT=0 BEGIN TRANSACTION;")
                cursor.execute(
                    "DECLARE @result int; EXEC @result=sys.sp_getapplock @Resource=?, @LockMode=?, @LockOwner='Transaction', @LockTimeout=10000; SELECT @result;",
                    ("ontology-fusion:" + scope.key, "Exclusive" if write else "Shared"))
                result = cursor.fetchone()
                if result is None or int(result[0]) < 0:
                    raise TemporalConflict("Could not acquire the submission transaction lock")
            yield cursor
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()


class _PostgresCursor:
    """Small DB-API compatibility layer for the shared canonical DML.

    SQL statements in _FactStore use question-mark placeholders. Only the
    trusted, static SQL in that class passes through this adapter; callers
    must never supply SQL syntax as a value.
    """

    def __init__(self, cursor: Any):
        self._cursor = cursor

    def execute(self, statement: str, params: Any = ()) -> "_PostgresCursor":
        self._cursor.execute(statement.replace("?", "%s"), params)
        return self

    def fetchone(self) -> Any:
        return self._cursor.fetchone()

    def fetchall(self) -> Any:
        return self._cursor.fetchall()

    @property
    def description(self) -> Any:
        return self._cursor.description

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount


class PostgreSQLFactStore(_FactStore):
    """PostgreSQL canonical store with scoped transactional advisory locks.

    Apply sql/002_postgresql_canonical_facts.sql using a migration identity.
    Supply a factory returning fresh psycopg connections with autocommit=False.
    The application role must not have schema/DDL privileges. Tenant scoping
    is explicit in every query; production deployments must also configure
    database roles and, where applicable, RLS for defense in depth.
    """

    _slot_json_field = "(CAST(s.slot_json AS json) ->> '{}') COLLATE \"C\""
    _text_bytes = "octet_length({})"

    def __init__(self, connection_factory: Callable[[], Any], *, statement_timeout_ms: int = 15000,
                 lock_timeout_ms: int = 3000):
        if not 1 <= lock_timeout_ms <= statement_timeout_ms <= 120000:
            raise ValueError("Invalid PostgreSQL statement/lock timeout bounds")
        self._connect = connection_factory
        self.statement_timeout_ms, self.lock_timeout_ms = statement_timeout_ms, lock_timeout_ms

    @contextmanager
    def _session(self, *, write: bool = False, scope: Scope | None = None) -> Iterator[Any]:
        if write and scope is None:
            raise ValueError("A PostgreSQL write requires a scope")
        connection = self._connect()
        cursor = None
        try:
            if getattr(connection, "autocommit", False):
                raise ValueError("PostgreSQL connections must have autocommit=False")
            cursor = connection.cursor()
            # Set isolation before the lock SELECT: a REPEATABLE READ snapshot
            # acquired before waiting could miss the writer we just waited for.
            cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            cursor.execute("SELECT set_config('statement_timeout', %s, true)",
                           (str(self.statement_timeout_ms),))
            cursor.execute("SELECT set_config('lock_timeout', %s, true)", (str(self.lock_timeout_ms),))
            if scope is not None:
                # Serialize all writes in a submission, including a first slot
                # insert. Shared locks protect consistent multi-query reads.
                lock = "pg_advisory_xact_lock" if write else "pg_advisory_xact_lock_shared"
                cursor.execute(f"SELECT {lock}(hashtextextended(%s, 0))", (scope.key,))
            yield _PostgresCursor(cursor)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()
