# PostgreSQL-only live persistence architecture

## Decision
The live canonical fact store is **PostgreSQL only**. Azure SQL is not a supported live runtime option. PostgreSQL also has reference implementations for identity review, audit events and lineage. **They are not automatically wired into all mutation paths.** The offline demonstration still uses SQLite as an in-process test fixture; it is not a live deployment database.

## Storage ownership
- PostgreSQL `of_slots`, `of_versions`, `of_commands`, `of_outbox`: canonical bitemporal fact versions and reliable projection events.
- PostgreSQL `of_identity_proposals`, `of_identity_events`: reversible human-reviewed identity mappings.
- PostgreSQL `of_governance_audit`, `of_governance_lineage`: hash-chained events and metadata lineage.
- Blob/OneLake: immutable PDFs, Markdown, evidence, approved Turtle ontology and SHACL artifacts.
- RDFLib: generates RDF snapshots; **no native SPARQL/RDF graph database** is implied by PostgreSQL.
- PostgreSQL `of_graph_generations`, `of_graph_active`, `of_graph_nodes`, `of_graph_assertions`: derived persistent graph with canonical foreign keys, both time dimensions and strict freshness. See [the deep design](graph/GRAPH_PROJECTION_DESIGN.md).
- Fabric and Foundry IQ remain optional retrieval and analytical integrations, not authoritative databases.

## Migration
1. Use the existing PostgreSQL 15+ database and separate migration/runtime roles. Configure TLS verification and approved credential rotation.
2. Apply `sql/002_postgresql_canonical_facts.sql` and, for graph persistence, `sql/004_postgresql_graph_projection.sql` transactionally with the migration role. `sql/003_postgresql_governance.sql` is optional for the separate governance modules.
3. Migrate existing SQLite reference records or Azure SQL facts only using an explicit audited export/import and reconciliation procedure. This repository does not contain a verified production data migration.
4. Set `FUSION_CANONICAL_BACKEND=postgres` and `FUSION_POSTGRES_DSN` from secret management. Never commit a real DSN.
5. Verify temporal queries, outbox replay, concurrency, tenant isolation, audit consistency and rollback before production cutover.

## Security gates not yet met
The registry classes require the caller to provide `tenant` and `actor`; a production API must derive both from verified Entra identity. The new projection tables include RLS tested locally under a nonowner role; canonical/governance RLS and deployment privileges still need review. Do not let arbitrary SQL clients set their own trusted scope. The hash chain is not a complete externally anchored immutable audit system. Independent review and separation of duties must be enforced in the API and transactions. Real local PostgreSQL tests have run; Azure tenant security and operations have not. See [the actual verification](../verification/GRAPH_PROJECTION_RESULTS.md).

## Code reading order
`runtime.py` → `temporal.py` → `postgres_governance.py` → `sql/002_postgresql_canonical_facts.sql` → `sql/003_postgresql_governance.sql` → `docs/GOVERNANCE.md`.
