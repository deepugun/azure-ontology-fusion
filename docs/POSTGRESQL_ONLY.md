# PostgreSQL-only live persistence architecture

## Decision
The Azure production target is **Azure HorizonDB running PostgreSQL 17**. The live store uses the PostgreSQL protocol and schema. Existing standard PostgreSQL deployments retain their DSN behavior. Azure SQL is not a supported live runtime option. PostgreSQL also has reference implementations for identity review, audit events and lineage. **They are not automatically wired into all mutation paths.** The offline demonstration still uses SQLite as an in-process test fixture; it is not a live deployment database.

## Storage ownership
- PostgreSQL `of_slots`, `of_versions`, `of_commands`, `of_outbox`: canonical bitemporal fact versions and reliable projection events.
- PostgreSQL `of_identity_proposals`, `of_identity_events`: reversible human-reviewed identity mappings.
- PostgreSQL `of_governance_audit`, `of_governance_lineage`: hash-chained events and metadata lineage.
- Blob/OneLake: immutable PDFs, Markdown, evidence, approved Turtle ontology and SHACL artifacts.
- RDFLib: generates RDF snapshots; **no native SPARQL/RDF graph database** is implied by PostgreSQL.
- PostgreSQL `of_graph_generations`, `of_graph_active`, `of_graph_nodes`, `of_graph_assertions`: derived persistent graph with canonical foreign keys, both time dimensions and strict freshness. See [the deep design](graph/GRAPH_PROJECTION_DESIGN.md).
- Fabric and Foundry IQ remain optional retrieval and analytical integrations, not authoritative databases.

## Migration
For a new Azure deployment or an existing PostgreSQL source, follow the [HorizonDB deployment, cutover and rollback runbook](HORIZONDB_MIGRATION.md). It covers identity mapping, the writer endpoint, the order of schema application, a write freeze, content-level reconciliation and safe recovery after destination writes. Use the [backend guide](POSTGRESQL_BACKEND.md) for the connector modes and relational contract.

SQLite reference records and Azure SQL facts require a separately reviewed export, transformation and reconciliation plan. Their data layouts and identity semantics require explicit mapping to the PostgreSQL schema.

## Security gates not yet met
The registry classes require the caller to provide `tenant` and `actor`; a production API must derive both from verified Entra identity. The new projection tables include RLS tested locally under a nonowner role; canonical/governance RLS and deployment privileges still need review. Do not let arbitrary SQL clients set their own trusted scope. The hash chain is not a complete externally anchored immutable audit system. Independent review and separation of duties must be enforced in the API and transactions. Real local PostgreSQL tests have run; Azure tenant security and operations have not. See [the actual verification](../verification/GRAPH_PROJECTION_RESULTS.md).

## Code reading order
`runtime.py` → `temporal.py` → `postgres_governance.py` → `sql/002_postgresql_canonical_facts.sql` → `sql/003_postgresql_governance.sql` → `docs/GOVERNANCE.md`.
