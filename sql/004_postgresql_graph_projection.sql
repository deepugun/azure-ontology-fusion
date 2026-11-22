-- Application migration, PostgreSQL 15+. Apply after 002 with a migration role.
-- No infrastructure, extension, role, or external database is created here.
-- Scope is a trusted application context, not authorization for arbitrary SQL clients.
-- Runtime roles must not own these tables, bypass RLS, or have DDL/TRUNCATE rights.

CREATE UNIQUE INDEX IF NOT EXISTS ux_of_versions_scope_slot_version
    ON of_versions(scope_key, slot_key, version_id);

CREATE TABLE IF NOT EXISTS of_graph_generations (
    scope_key text NOT NULL CHECK (scope_key ~ '^[0-9a-f]{64}$'),
    generation_id text NOT NULL CHECK (generation_id ~ '^[0-9a-f]{64}$'),
    canonical_sha256 text NOT NULL CHECK (canonical_sha256 ~ '^[0-9a-f]{64}$'),
    ontology_sha256 text NOT NULL CHECK (ontology_sha256 ~ '^[0-9a-f]{64}$'),
    projector_version text NOT NULL,
    source_fact_versions integer NOT NULL CHECK (source_fact_versions >= 0),
    source_slot_revisions jsonb NOT NULL CHECK (jsonb_typeof(source_slot_revisions) = 'object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (scope_key, generation_id)
);

CREATE TABLE IF NOT EXISTS of_graph_active (
    scope_key text PRIMARY KEY,
    generation_id text NOT NULL,
    activated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (scope_key, generation_id)
        REFERENCES of_graph_generations(scope_key, generation_id)
);

CREATE TABLE IF NOT EXISTS of_graph_nodes (
    scope_key text NOT NULL,
    generation_id text NOT NULL,
    iri text NOT NULL CHECK (length(iri) > 0),
    kind text NOT NULL CHECK (kind IN ('entity', 'ontology_class')),
    PRIMARY KEY (scope_key, generation_id, iri),
    FOREIGN KEY (scope_key, generation_id)
        REFERENCES of_graph_generations(scope_key, generation_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS of_graph_assertions (
    scope_key text NOT NULL,
    generation_id text NOT NULL,
    version_id text NOT NULL,
    assertion_id text NOT NULL,
    slot_key text NOT NULL,
    subject_iri text NOT NULL,
    predicate_iri text NOT NULL,
    object_iri text,
    kind text NOT NULL CHECK (kind IN ('literal', 'relationship', 'membership')),
    value_json jsonb NOT NULL,
    qualifiers_json jsonb NOT NULL CHECK (jsonb_typeof(qualifiers_json) = 'object'),
    literal_lexical text,
    literal_datatype text,
    literal_language text,
    valid_from timestamptz NOT NULL,
    valid_to timestamptz,
    recorded_from timestamptz NOT NULL,
    recorded_to timestamptz,
    evidence_json jsonb NOT NULL CHECK (
        jsonb_typeof(evidence_json) = 'array' AND jsonb_array_length(evidence_json) > 0
    ),
    ontology_version text NOT NULL CHECK (length(ontology_version) > 0),
    revision integer NOT NULL CHECK (revision > 0),
    derived_from text,
    PRIMARY KEY (scope_key, generation_id, version_id),
    UNIQUE (scope_key, generation_id, assertion_id),
    FOREIGN KEY (scope_key, generation_id)
        REFERENCES of_graph_generations(scope_key, generation_id) ON DELETE CASCADE,
    FOREIGN KEY (scope_key, slot_key, version_id)
        REFERENCES of_versions(scope_key, slot_key, version_id),
    FOREIGN KEY (scope_key, slot_key) REFERENCES of_slots(scope_key, slot_key),
    FOREIGN KEY (scope_key, generation_id, subject_iri)
        REFERENCES of_graph_nodes(scope_key, generation_id, iri),
    FOREIGN KEY (scope_key, generation_id, object_iri)
        REFERENCES of_graph_nodes(scope_key, generation_id, iri),
    FOREIGN KEY (scope_key, generation_id, derived_from)
        REFERENCES of_graph_assertions(scope_key, generation_id, version_id)
        DEFERRABLE INITIALLY DEFERRED,
    CHECK (valid_to IS NULL OR valid_from < valid_to),
    CHECK (recorded_to IS NULL OR recorded_from < recorded_to),
    CHECK (derived_from IS NULL OR derived_from <> version_id),
    CHECK (
        (kind = 'literal' AND object_iri IS NULL AND literal_lexical IS NOT NULL)
        OR
        (kind IN ('relationship', 'membership') AND object_iri IS NOT NULL
            AND literal_lexical IS NULL AND literal_datatype IS NULL AND literal_language IS NULL)
    ),
    CHECK ((kind = 'membership') =
        (predicate_iri = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type')),
    CHECK (literal_language IS NULL OR literal_datatype IS NULL)
);

CREATE INDEX IF NOT EXISTS ix_of_graph_assertions_outgoing
    ON of_graph_assertions(scope_key, generation_id, subject_iri, predicate_iri)
    WHERE kind = 'relationship';
CREATE INDEX IF NOT EXISTS ix_of_graph_assertions_incoming
    ON of_graph_assertions(scope_key, generation_id, object_iri, predicate_iri)
    WHERE kind = 'relationship';
CREATE INDEX IF NOT EXISTS ix_of_graph_assertions_snapshot
    ON of_graph_assertions(scope_key, generation_id, valid_from, recorded_from);

-- Deliberately no materialized "current" graph or unversioned node properties.
-- Edges are relationship assertion rows selected by BOTH query times.
-- The application only INSERTs generations/nodes/assertions and UPSERTs the active
-- pointer. Grant runtime roles accordingly; immutability is not a cryptographic guarantee.

ALTER TABLE of_graph_generations ENABLE ROW LEVEL SECURITY;
ALTER TABLE of_graph_generations FORCE ROW LEVEL SECURITY;
ALTER TABLE of_graph_active ENABLE ROW LEVEL SECURITY;
ALTER TABLE of_graph_active FORCE ROW LEVEL SECURITY;
ALTER TABLE of_graph_nodes ENABLE ROW LEVEL SECURITY;
ALTER TABLE of_graph_nodes FORCE ROW LEVEL SECURITY;
ALTER TABLE of_graph_assertions ENABLE ROW LEVEL SECURITY;
ALTER TABLE of_graph_assertions FORCE ROW LEVEL SECURITY;

DO $projection_rls$
DECLARE
    projection_table text;
BEGIN
    FOREACH projection_table IN ARRAY ARRAY[
        'of_graph_generations', 'of_graph_active', 'of_graph_nodes', 'of_graph_assertions'
    ] LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_policy
            WHERE polrelid = to_regclass(projection_table) AND polname = 'of_graph_scope'
        ) THEN
            EXECUTE format(
                'CREATE POLICY of_graph_scope ON %I '
                'USING (scope_key = current_setting(''app.scope_key'', true)) '
                'WITH CHECK (scope_key = current_setting(''app.scope_key'', true))',
                projection_table
            );
        END IF;
    END LOOP;
END
$projection_rls$;
