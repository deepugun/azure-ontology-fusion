-- PostgreSQL 15+ canonical facts; run with a migration identity, not the runtime identity.
-- Use UTF-8 and database-enforced constraints. All timestamp strings are canonical UTC ISO 8601.
CREATE TABLE IF NOT EXISTS of_slots (
 scope_key text NOT NULL, slot_key text NOT NULL, tenant_id text NOT NULL,
 knowledge_base_id text NOT NULL, submission_id text NOT NULL,
 slot_json text NOT NULL, revision integer NOT NULL CHECK (revision >= 1),
 latest_recorded text NOT NULL, PRIMARY KEY(scope_key,slot_key));
CREATE TABLE IF NOT EXISTS of_versions (
 version_id text PRIMARY KEY, scope_key text NOT NULL, slot_key text NOT NULL,
 value_json text NOT NULL, valid_from text NOT NULL, valid_to text,
 recorded_from text NOT NULL, recorded_to text, evidence_json text NOT NULL,
 ontology_version text NOT NULL, revision integer NOT NULL, derived_from text,
 FOREIGN KEY(scope_key,slot_key) REFERENCES of_slots(scope_key,slot_key),
 CHECK(valid_to IS NULL OR valid_from < valid_to),
 CHECK(recorded_to IS NULL OR recorded_from < recorded_to));
CREATE INDEX IF NOT EXISTS ix_of_versions_asof ON of_versions(scope_key,slot_key,recorded_to,valid_from);
CREATE TABLE IF NOT EXISTS of_commands (
 scope_key text NOT NULL, command_id text NOT NULL, payload_hash text NOT NULL,
 result_json text NOT NULL, PRIMARY KEY(scope_key,command_id));
CREATE TABLE IF NOT EXISTS of_outbox (
 event_id text PRIMARY KEY, scope_key text NOT NULL, payload_json text NOT NULL,
 created_at text NOT NULL, delivered_at text);
CREATE INDEX IF NOT EXISTS ix_of_outbox_pending ON of_outbox(scope_key,delivered_at,created_at);
-- Do not grant schema ownership or DDL privileges to the runtime principal.
