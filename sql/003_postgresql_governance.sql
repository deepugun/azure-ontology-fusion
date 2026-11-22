-- PostgreSQL 15+: apply with migration role, not runtime role.
-- Application tenant scoping is mandatory; production must additionally enforce RLS.
CREATE TABLE IF NOT EXISTS of_identity_proposals (
 id uuid PRIMARY KEY, tenant text NOT NULL, entity_type text NOT NULL,
 left_id text NOT NULL, right_id text NOT NULL, reason text NOT NULL,
 score double precision NOT NULL CHECK(score BETWEEN 0 AND 1),
 status text NOT NULL CHECK(status IN ('pending','approved','rejected','revoked')),
 version integer NOT NULL CHECK(version > 0),
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK(left_id < right_id), UNIQUE(tenant,entity_type,left_id,right_id));
CREATE INDEX IF NOT EXISTS of_identity_active_idx ON of_identity_proposals(tenant,entity_type,status);
CREATE TABLE IF NOT EXISTS of_identity_events (
 event_id uuid PRIMARY KEY, proposal_id uuid NOT NULL REFERENCES of_identity_proposals(id),
 tenant text NOT NULL, actor text NOT NULL, action text NOT NULL,
 rationale text NOT NULL, version integer NOT NULL, occurred_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(proposal_id,version));
CREATE TABLE IF NOT EXISTS of_governance_audit (
 sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 tenant text NOT NULL, actor text NOT NULL, action text NOT NULL,
 resource text NOT NULL, occurred_at timestamptz NOT NULL DEFAULT now(),
 previous_hash text NOT NULL, event_hash text NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS of_governance_lineage (
 tenant text NOT NULL, upstream text NOT NULL, downstream text NOT NULL,
 relationship text NOT NULL, audit_sequence bigint NOT NULL REFERENCES of_governance_audit(sequence),
 PRIMARY KEY(tenant,upstream,downstream,relationship), CHECK(upstream<>downstream));
-- RLS requires authenticated tenant context from a trusted server, never a client-supplied tenant.
-- Migration role is not the runtime role. Deny runtime TRUNCATE/DDL and restrict audit UPDATE/DELETE.
