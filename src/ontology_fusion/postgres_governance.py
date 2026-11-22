"""PostgreSQL governance backends; explicit transaction boundaries and tenant filters.

These are database-level reference services, not authenticated HTTP endpoints.
Callers must derive tenant and actor from verified identity claims.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4
from .identity_registry import IdentityDecision, _required
from .governance import GovernanceLedger, GovernanceError


class PostgreSQLIdentityRegistry:
    def __init__(self, connection_factory):
        self._connect = connection_factory

    def propose(self, *, tenant, entity_type, left_id, right_id, reason, score, actor):
        for key, val in (
            ("tenant", tenant),
            ("entity_type", entity_type),
            ("left_id", left_id),
            ("right_id", right_id),
            ("reason", reason),
            ("actor", actor),
        ):
            _required(val, key)
        if left_id == right_id or not isinstance(score, (int, float)) or not 0 <= score <= 1:
            raise ValueError("invalid identity pair or score")
        left_id, right_id = sorted((left_id, right_id))
        pid = uuid4()
        with self._connect() as conn:
            with conn.transaction():
                conn.execute(
                    """INSERT INTO of_identity_proposals
                    (id,tenant,entity_type,left_id,right_id,reason,score,status,version)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,'pending',1)""",
                    (pid, tenant, entity_type, left_id, right_id, reason, score),
                )
                conn.execute(
                    """INSERT INTO of_identity_events
                    (event_id,proposal_id,tenant,actor,action,rationale,version)
                    VALUES (%s,%s,%s,%s,'proposed',%s,1)""",
                    (uuid4(), pid, tenant, actor, reason),
                )
        return IdentityDecision(str(pid), "pending", 1, left_id, right_id, entity_type)

    def get(self, *, tenant, proposal_id):
        _required(tenant, "tenant")
        _required(proposal_id, "proposal_id")
        with self._connect() as conn:
            row = conn.execute(
                """SELECT id,status,version,left_id,right_id,entity_type
                FROM of_identity_proposals WHERE tenant=%s AND id=%s""",
                (tenant, proposal_id),
            ).fetchone()
        if not row:
            raise KeyError("proposal not found in tenant")
        return IdentityDecision(str(row[0]), *row[1:])

    def decide(self, *, tenant, proposal_id, decision, expected_version, actor, rationale):
        for k, v in (
            ("tenant", tenant),
            ("proposal_id", proposal_id),
            ("actor", actor),
            ("rationale", rationale),
        ):
            _required(v, k)
        if (
            decision not in ("approved", "rejected", "revoked")
            or type(expected_version) is not int
            or expected_version < 1
        ):
            raise ValueError("invalid decision or version")
        with self._connect() as conn:
            with conn.transaction():
                # Tenant advisory lock serializes approvals across distinct proposals sharing identities.
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (tenant,))
                row = conn.execute(
                    """SELECT status,version,left_id,right_id,entity_type
                    FROM of_identity_proposals WHERE tenant=%s AND id=%s FOR UPDATE""",
                    (tenant, proposal_id),
                ).fetchone()
                if row is None:
                    raise KeyError("proposal not found in tenant")
                status, version, left, right, entity_type = row
                if version != expected_version:
                    raise ValueError("stale decision version")
                if not (
                    (status == "pending" and decision in ("approved", "rejected"))
                    or (status == "approved" and decision == "revoked")
                ):
                    raise ValueError("invalid state transition")
                if decision == "approved":
                    conflict = conn.execute(
                        """SELECT id FROM of_identity_proposals
                      WHERE tenant=%s AND entity_type=%s AND status='approved' AND id<>%s
                      AND (left_id=ANY(%s) OR right_id=ANY(%s)) LIMIT 1""",
                        (tenant, entity_type, proposal_id, [left, right], [left, right]),
                    ).fetchone()
                    if conflict:
                        raise ValueError("conflicting approved identity link")
                conn.execute(
                    """UPDATE of_identity_proposals SET status=%s,version=%s,updated_at=now()
                  WHERE tenant=%s AND id=%s""",
                    (decision, version + 1, tenant, proposal_id),
                )
                conn.execute(
                    """INSERT INTO of_identity_events
                  (event_id,proposal_id,tenant,actor,action,rationale,version)
                  VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (uuid4(), proposal_id, tenant, actor, decision, rationale, version + 1),
                )
        return self.get(tenant=tenant, proposal_id=proposal_id)

    def history(self, *, tenant, proposal_id):
        self.get(tenant=tenant, proposal_id=proposal_id)
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT actor,action,rationale,version,occurred_at
                FROM of_identity_events WHERE tenant=%s AND proposal_id=%s ORDER BY version""",
                (tenant, proposal_id),
            ).fetchall()
        return [
            dict(actor=a, action=b, rationale=c, version=d, occurred_at=e.isoformat())
            for a, b, c, d, e in rows
        ]

    def approved_links(self, *, tenant):
        _required(tenant, "tenant")
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT id,status,version,left_id,right_id,entity_type
                FROM of_identity_proposals WHERE tenant=%s AND status='approved'
                ORDER BY entity_type,left_id,right_id""",
                (tenant,),
            ).fetchall()
        return [IdentityDecision(str(r[0]), *r[1:]) for r in rows]


class PostgreSQLGovernanceLedger:
    """Tamper-evident local DB chain, not immutable external audit storage."""

    def __init__(self, connection_factory):
        self._connect = connection_factory

    def _append(self, conn, tenant, actor, action, resource):
        conn.execute("SELECT pg_advisory_xact_lock(947293004)")
        prev = conn.execute(
            "SELECT event_hash FROM of_governance_audit ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        previous = prev[0] if prev else "GENESIS"
        at = datetime.now(timezone.utc)
        row = conn.execute(
            """INSERT INTO of_governance_audit
            (tenant,actor,action,resource,occurred_at,previous_hash,event_hash)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING sequence""",
            (tenant, actor, action, resource, at, previous, "pending-" + str(uuid4())),
        ).fetchone()
        sequence = row[0]
        digest = GovernanceLedger._hash(
            dict(
                sequence=sequence,
                tenant=tenant,
                actor=actor,
                action=action,
                resource=resource,
                occurred_at=at.isoformat(),
                previous_hash=previous,
            )
        )
        conn.execute("UPDATE of_governance_audit SET event_hash=%s WHERE sequence=%s", (digest, sequence))
        return dict(
            sequence=sequence,
            tenant=tenant,
            actor=actor,
            action=action,
            resource=resource,
            occurred_at=at.isoformat(),
            previous_hash=previous,
            event_hash=digest,
        )

    def append(self, *, tenant, actor, action, resource):
        for k, v in (("tenant", tenant), ("actor", actor), ("action", action), ("resource", resource)):
            GovernanceLedger._validate(v, k)
        with self._connect() as conn:
            with conn.transaction():
                return self._append(conn, tenant, actor, action, resource)

    def add_lineage(self, *, tenant, actor, upstream, downstream, relationship):
        for k, v in (
            ("tenant", tenant),
            ("actor", actor),
            ("upstream", upstream),
            ("downstream", downstream),
            ("relationship", relationship),
        ):
            GovernanceLedger._validate(v, k)
        if upstream == downstream:
            raise GovernanceError("self-referential lineage is not allowed")
        with self._connect() as conn:
            with conn.transaction():
                event = self._append(conn, tenant, actor, "lineage.add", f"{upstream}->{downstream}")
                conn.execute(
                    """INSERT INTO of_governance_lineage
                    (tenant,upstream,downstream,relationship,audit_sequence) VALUES (%s,%s,%s,%s,%s)""",
                    (tenant, upstream, downstream, relationship, event["sequence"]),
                )
                return event

    def lineage(self, tenant, resource):
        GovernanceLedger._validate(tenant, "tenant")
        GovernanceLedger._validate(resource, "resource")
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT upstream,downstream,relationship FROM of_governance_lineage
                WHERE tenant=%s AND (upstream=%s OR downstream=%s) ORDER BY upstream,downstream""",
                (tenant, resource, resource),
            ).fetchall()
        return [dict(upstream=u, downstream=d, relationship=r) for u, d, r in rows]

    def verify_chain(self):
        with self._connect() as conn:
            rows = conn.execute("""SELECT sequence,tenant,actor,action,resource,occurred_at,previous_hash,event_hash
                FROM of_governance_audit ORDER BY sequence""").fetchall()
        previous = "GENESIS"
        for seq, tenant, actor, action, resource, at, prev, digest in rows:
            record = dict(
                sequence=seq,
                tenant=tenant,
                actor=actor,
                action=action,
                resource=resource,
                occurred_at=at.isoformat(),
                previous_hash=prev,
            )
            if prev != previous or GovernanceLedger._hash(record) != digest:
                return False
            previous = digest
        return True
