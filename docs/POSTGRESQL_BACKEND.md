# PostgreSQL canonical fact backend

## Why
A transactional, managed PostgreSQL service holds the authoritative FactSlots, bitemporal versions, idempotency commands and outbox without requiring a separate operational graph database. The new [graph projection](graph/GRAPH_PROJECTION_DESIGN.md) stores queryable graph assertions in PostgreSQL too. This does not create a native RDF/OWL/SPARQL server; RDFLib continues to provide interoperable exports. PostgreSQL is the only supported live canonical backend; Azure SQL runtime selection is rejected.

## Setup
1. Use the existing PostgreSQL 15+ instance with TLS, backups, private networking, monitoring, and a restricted application role.
2. With a separate migration identity, apply `sql/002_postgresql_canonical_facts.sql` once.
3. Use the project’s locked Python installation or the released image, which includes the PostgreSQL driver. [Setup](../README.md)
4. For live Azure runtime, set `FUSION_CANONICAL_BACKEND=postgres` and `FUSION_POSTGRES_DSN` from approved secret management; all other Azure configuration and approved ontology manifest requirements remain.
5. Run optional integration tests with `FUSION_TEST_POSTGRES_DSN` pointing at a **disposable migrated database**: `python -m pytest tests/test_postgres_backend.py -q`.

## Design and limitations
- Reuses existing bitemporal commit, batch, as-of, history, idempotency and outbox logic. Transaction-scoped advisory locks serialize writes by submission, including previously nonexistent slots.
- Uses existing UTC ISO-8601 text representation for compatibility with the original implementation. A future migration may use native `timestamptz` and range constraints after cross-backend contract tests.
- Application scope checks are not a substitute for a database RLS policy. Add tenant-specific roles/RLS before multi-tenant production use; review SQL privileges and schema ownership.
- Runtime currently expects a configured DSN; passwordless Azure PostgreSQL Entra token rotation and pooling are not implemented. Use approved secrets; do not put credentials in source control.
- Local PostgreSQL transaction, concurrency, rollback and graph RLS tests are included and executed; see the [recorded graph verification](../verification/GRAPH_PROJECTION_RESULTS.md). No Azure deployment, general migration runner, production load benchmark or tenant recovery validation is implied. Verify backup/restore, PITR, TLS, observability and failure recovery in the target tenant.
- This is **canonical relational storage**, not a deployed native RDF graph database or a full migration of the identity/audit/lineage registries.

## Decision
Use one PostgreSQL canonical transaction engine and derived PostgreSQL/RDF graph projections. Do not introduce a second writable source of truth. See `docs/DECISIONS.md` and the detailed graph ADR.
