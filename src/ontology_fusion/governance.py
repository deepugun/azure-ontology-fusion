"""Local, append-only audit and lineage reference implementation.

Not a substitute for Azure SQL transactional audit, immutable storage or Purview.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
import sqlite3
from pathlib import Path


class GovernanceError(ValueError):
    pass


@dataclass(frozen=True)
class AuditEvent:
    sequence: int
    tenant: str
    actor: str
    action: str
    resource: str
    occurred_at: str
    previous_hash: str
    event_hash: str


class GovernanceLedger:
    """Tamper-evident *local* ledger. External anchoring is required for tamper resistance."""

    def __init__(self, database: str | Path):
        self.database = str(database)
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS audit_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
                    resource TEXT NOT NULL, occurred_at TEXT NOT NULL,
                    previous_hash TEXT NOT NULL, event_hash TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS lineage_edges (
                    tenant TEXT NOT NULL, upstream TEXT NOT NULL, downstream TEXT NOT NULL,
                    relationship TEXT NOT NULL, audit_seq INTEGER NOT NULL,
                    PRIMARY KEY (tenant, upstream, downstream, relationship),
                    FOREIGN KEY(audit_seq) REFERENCES audit_events(seq)
                );
            """)

    def _connect(self):
        conn = sqlite3.connect(self.database, timeout=10)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    @staticmethod
    def _validate(value: str, name: str):
        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > 256
            or re.search(r"[\r\n\x00-\x1f]", value)
        ):
            raise GovernanceError(f"invalid {name}")
        return value.strip()

    @staticmethod
    def _hash(record: dict) -> str:
        return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _append(self, conn, tenant: str, actor: str, action: str, resource: str) -> AuditEvent:
        previous = conn.execute("SELECT event_hash FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
        prev = previous[0] if previous else "GENESIS"
        timestamp = datetime.now(timezone.utc).isoformat()
        cursor = conn.execute(
            "INSERT INTO audit_events (tenant,actor,action,resource,occurred_at,previous_hash,event_hash) VALUES (?,?,?,?,?,?,?)",
            (tenant, actor, action, resource, timestamp, prev, "pending"),
        )
        seq = cursor.lastrowid
        record = dict(
            sequence=seq,
            tenant=tenant,
            actor=actor,
            action=action,
            resource=resource,
            occurred_at=timestamp,
            previous_hash=prev,
        )
        digest = self._hash(record)
        conn.execute("UPDATE audit_events SET event_hash=? WHERE seq=?", (digest, seq))
        return AuditEvent(seq, tenant, actor, action, resource, timestamp, prev, digest)

    def append(self, *, tenant: str, actor: str, action: str, resource: str) -> AuditEvent:
        fields = [
            self._validate(v, k)
            for k, v in locals().items()
            if k in {"tenant", "actor", "action", "resource"}
        ]
        del fields
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return self._append(conn, tenant, actor, action, resource)

    def add_lineage(
        self, *, tenant: str, actor: str, upstream: str, downstream: str, relationship: str
    ) -> AuditEvent:
        for name, value in [
            ("tenant", tenant),
            ("actor", actor),
            ("upstream", upstream),
            ("downstream", downstream),
            ("relationship", relationship),
        ]:
            self._validate(value, name)
        if upstream == downstream:
            raise GovernanceError("self-referential lineage is not allowed")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM lineage_edges WHERE tenant=? AND upstream=? AND downstream=? AND relationship=?",
                (tenant, upstream, downstream, relationship),
            ).fetchone():
                raise GovernanceError("lineage edge already exists")
            event = self._append(conn, tenant, actor, "lineage.add", f"{upstream}->{downstream}")
            conn.execute(
                "INSERT INTO lineage_edges VALUES (?,?,?,?,?)",
                (tenant, upstream, downstream, relationship, event.sequence),
            )
            return event

    def lineage(self, tenant: str, resource: str) -> list[dict]:
        self._validate(tenant, "tenant")
        self._validate(resource, "resource")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT upstream,downstream,relationship FROM lineage_edges WHERE tenant=? AND (upstream=? OR downstream=?) ORDER BY upstream,downstream",
                (tenant, resource, resource),
            ).fetchall()
        return [dict(upstream=u, downstream=d, relationship=r) for u, d, r in rows]

    def verify_chain(self) -> bool:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT seq,tenant,actor,action,resource,occurred_at,previous_hash,event_hash FROM audit_events ORDER BY seq"
            ).fetchall()
        prev = "GENESIS"
        for seq, tenant, actor, action, resource, at, previous, digest in rows:
            record = dict(
                sequence=seq,
                tenant=tenant,
                actor=actor,
                action=action,
                resource=resource,
                occurred_at=at,
                previous_hash=previous,
            )
            if previous != prev or self._hash(record) != digest:
                return False
            prev = digest
        return True
