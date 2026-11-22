-- Application schema only. Execute against an EXISTING Azure SQL database.
-- Explicit four-column application bitemporality: valid time + recorded time.
-- UTC ISO timestamps have fixed width and binary collation so lexical comparison
-- equals chronological comparison. The runtime normalizes offsets to UTC.
-- This intentionally does not confuse SQL SYSTEM_TIME with business valid time.
SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF OBJECT_ID(N'dbo.of_slots', N'U') IS NULL
CREATE TABLE dbo.of_slots (
    scope_key char(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    slot_key char(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    tenant_id nvarchar(128) NOT NULL,
    knowledge_base_id nvarchar(128) NOT NULL,
    submission_id nvarchar(128) NOT NULL,
    slot_json nvarchar(max) NOT NULL CHECK (ISJSON(slot_json)=1),
    revision bigint NOT NULL CHECK (revision>0),
    latest_recorded char(27) COLLATE Latin1_General_100_BIN2 NOT NULL,
    CONSTRAINT pk_of_slots PRIMARY KEY (scope_key,slot_key)
);

IF OBJECT_ID(N'dbo.of_versions', N'U') IS NULL
BEGIN
CREATE TABLE dbo.of_versions (
    version_id char(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
    scope_key char(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    slot_key char(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    -- JSON scalars are permitted; ISJSON without a type argument accepts only
    -- arrays/objects on older engines, so the Python boundary validates values.
    value_json nvarchar(max) NOT NULL,
    valid_from char(27) COLLATE Latin1_General_100_BIN2 NOT NULL,
    valid_to char(27) COLLATE Latin1_General_100_BIN2 NULL,
    recorded_from char(27) COLLATE Latin1_General_100_BIN2 NOT NULL,
    recorded_to char(27) COLLATE Latin1_General_100_BIN2 NULL,
    evidence_json nvarchar(max) NOT NULL CHECK (ISJSON(evidence_json)=1),
    ontology_version nvarchar(1024) NOT NULL,
    revision bigint NOT NULL,
    derived_from char(36) COLLATE Latin1_General_100_BIN2 NULL,
    CONSTRAINT fk_of_versions_slot FOREIGN KEY (scope_key,slot_key) REFERENCES dbo.of_slots(scope_key,slot_key),
    CONSTRAINT ck_of_valid_interval CHECK (valid_to IS NULL OR valid_from<valid_to),
    CONSTRAINT ck_of_recorded_interval CHECK (recorded_to IS NULL OR recorded_from<recorded_to)
);
CREATE INDEX ix_of_versions_asof ON dbo.of_versions(scope_key,slot_key,recorded_to,valid_from);
END;

IF OBJECT_ID(N'dbo.of_commands', N'U') IS NULL
CREATE TABLE dbo.of_commands (
    scope_key char(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    command_id nvarchar(128) COLLATE Latin1_General_100_BIN2 NOT NULL,
    payload_hash char(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    result_json nvarchar(max) NOT NULL CHECK (ISJSON(result_json)=1),
    CONSTRAINT pk_of_commands PRIMARY KEY (scope_key,command_id)
);

IF OBJECT_ID(N'dbo.of_outbox', N'U') IS NULL
BEGIN
CREATE TABLE dbo.of_outbox (
    event_id char(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
    scope_key char(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    payload_json nvarchar(max) NOT NULL CHECK (ISJSON(payload_json)=1),
    created_at char(27) COLLATE Latin1_General_100_BIN2 NOT NULL,
    delivered_at char(27) COLLATE Latin1_General_100_BIN2 NULL
);
CREATE INDEX ix_of_outbox_pending ON dbo.of_outbox(scope_key,delivered_at,created_at);
END;

COMMIT;
