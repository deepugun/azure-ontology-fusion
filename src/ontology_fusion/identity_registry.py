"""Audited, steward-approved identity links. SQLite is a local reference backend.

An approved link is an assertion of equivalence between two scoped source identities,
not a destructive merge. No source record or canonical fact is modified here.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def _required(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValueError(f"{name} must be a nonempty string of at most 512 characters")
    return value.strip()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class IdentityDecision:
    proposal_id: str
    status: str
    version: int
    left_id: str
    right_id: str
    entity_type: str


class IdentityRegistry:
    """Synchronous reference registry; callers must authenticate/authorize externally.

    Every method requires a tenant identifier; SQLite has no row-level security.
    Production use needs a tenant-enforcing API, managed SQL, and access auditing.
    """

    def __init__(self, database: str | Path):
        self.database = str(database)
        with self._connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS proposals (
              id TEXT PRIMARY KEY, tenant TEXT NOT NULL, entity_type TEXT NOT NULL,
              left_id TEXT NOT NULL, right_id TEXT NOT NULL, reason TEXT NOT NULL,
              score REAL NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              CHECK (status IN ('pending','approved','rejected','revoked')),
              CHECK (score >= 0 AND score <= 1),
              CHECK (left_id < right_id)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS proposal_pair
              ON proposals(tenant, entity_type, left_id, right_id);
            CREATE TABLE IF NOT EXISTS events (
              event_id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL,
              tenant TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
              rationale TEXT NOT NULL, version INTEGER NOT NULL,
              occurred_at TEXT NOT NULL,
              FOREIGN KEY(proposal_id) REFERENCES proposals(id)
            );
            CREATE INDEX IF NOT EXISTS events_by_proposal
              ON events(tenant, proposal_id, version);
            """)

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=5)
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA busy_timeout=5000')
        return db

    def propose(self, *, tenant: str, entity_type: str, left_id: str,
                right_id: str, reason: str, score: float, actor: str) -> IdentityDecision:
        tenant = _required(tenant, 'tenant')
        entity_type = _required(entity_type, 'entity_type')
        left_id = _required(left_id, 'left_id')
        right_id = _required(right_id, 'right_id')
        reason = _required(reason, 'reason')
        actor = _required(actor, 'actor')
        if left_id == right_id:
            raise ValueError('cannot link identity to itself')
        if not isinstance(score, (int, float)) or not 0 <= score <= 1:
            raise ValueError('score must be between zero and one')
        left_id, right_id = sorted((left_id, right_id))
        proposal_id, now = str(uuid4()), _now()
        with self._connect() as db:
            try:
                db.execute('BEGIN IMMEDIATE')
                db.execute('INSERT INTO proposals VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           (proposal_id, tenant, entity_type, left_id, right_id,
                            reason, score, 'pending', 1, now, now))
                self._event(db, proposal_id, tenant, actor, 'proposed', reason, 1)
            except sqlite3.IntegrityError as exc:
                raise ValueError('identity pair already has a proposal; review existing history') from exc
        return IdentityDecision(proposal_id, 'pending', 1, left_id, right_id, entity_type)

    @staticmethod
    def _event(db, proposal_id, tenant, actor, action, rationale, version):
        db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?)',
                   (str(uuid4()), proposal_id, tenant, actor, action,
                    rationale, version, _now()))

    def get(self, *, tenant: str, proposal_id: str) -> IdentityDecision:
        tenant = _required(tenant, 'tenant')
        proposal_id = _required(proposal_id, 'proposal_id')
        with self._connect() as db:
            row = db.execute('SELECT id,status,version,left_id,right_id,entity_type FROM proposals '
                             'WHERE tenant=? AND id=?', (tenant, proposal_id)).fetchone()
        if row is None:
            raise KeyError('proposal not found in tenant')
        return IdentityDecision(*row)

    def decide(self, *, tenant: str, proposal_id: str, decision: str,
               expected_version: int, actor: str, rationale: str) -> IdentityDecision:
        tenant = _required(tenant, 'tenant')
        proposal_id = _required(proposal_id, 'proposal_id')
        actor = _required(actor, 'actor')
        rationale = _required(rationale, 'rationale')
        if decision not in ('approved', 'rejected', 'revoked'):
            raise ValueError('unsupported decision')
        if not isinstance(expected_version, int) or expected_version < 1:
            raise ValueError('expected_version must be positive')
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status,version,left_id,right_id,entity_type FROM proposals '
                             'WHERE tenant=? AND id=?', (tenant, proposal_id)).fetchone()
            if row is None:
                raise KeyError('proposal not found in tenant')
            status, version, left_id, right_id, entity_type = row
            if version != expected_version:
                raise ValueError('stale decision version')
            if (status == 'pending' and decision not in ('approved','rejected')) or (status == 'approved' and decision != 'revoked') or status in ('rejected','revoked'):
                raise ValueError('invalid state transition')
            if decision == 'approved':
                # Prevent an identity from being simultaneously assigned to conflicting
                # direct counterparts. More complex equivalence clusters require steward policy.
                conflict = db.execute('''SELECT id FROM proposals WHERE tenant=? AND entity_type=?
                    AND status='approved' AND id<>? AND
                    (left_id IN (?,?) OR right_id IN (?,?))''',
                    (tenant, entity_type, proposal_id, left_id, right_id, left_id, right_id)).fetchone()
                if conflict:
                    raise ValueError('conflicting approved identity link')
            next_version = version + 1
            db.execute('UPDATE proposals SET status=?,version=?,updated_at=? WHERE id=? AND tenant=?',
                       (decision, next_version, _now(), proposal_id, tenant))
            self._event(db, proposal_id, tenant, actor, decision, rationale, next_version)
        return self.get(tenant=tenant, proposal_id=proposal_id)

    def history(self, *, tenant: str, proposal_id: str) -> list[dict]:
        tenant = _required(tenant, 'tenant')
        proposal_id = _required(proposal_id, 'proposal_id')
        self.get(tenant=tenant, proposal_id=proposal_id)
        with self._connect() as db:
            rows = db.execute('SELECT actor,action,rationale,version,occurred_at FROM events '
                              'WHERE tenant=? AND proposal_id=? ORDER BY version',
                              (tenant, proposal_id)).fetchall()
        return [dict(zip(('actor','action','rationale','version','occurred_at'), row)) for row in rows]

    def approved_links(self, *, tenant: str) -> list[IdentityDecision]:
        tenant = _required(tenant, 'tenant')
        with self._connect() as db:
            rows = db.execute('SELECT id,status,version,left_id,right_id,entity_type FROM proposals '
                              'WHERE tenant=? AND status=? ORDER BY entity_type,left_id,right_id',
                              (tenant, 'approved')).fetchall()
        return [IdentityDecision(*row) for row in rows]
