# PostgreSQL canonical fact backend

## Why
A transactional, managed PostgreSQL service holds the authoritative FactSlots, bitemporal versions, idempotency commands and outbox without requiring a separate operational graph database. The [graph projection](graph/GRAPH_PROJECTION_DESIGN.md) stores queryable graph assertions in PostgreSQL too. This does not create a native RDF/OWL/SPARQL server; RDFLib continues to provide interoperable exports. PostgreSQL is the only supported live canonical backend; Azure SQL runtime selection is rejected.

## Setup
1. On Azure, provision HorizonDB on PostgreSQL 17. In the same virtual network path as the workload, verify private DNS, TLS and a connection to the cluster's read/write endpoint as the workload identity. Follow the [deployment and migration runbook](HORIZONDB_MIGRATION.md).
2. For an empty database, have the schema owner apply canonical migration 002, optional governance migration 003 and graph migration 004 if graph operations are enabled. For an existing dataset, restore and reconcile the original schema and data before applying outstanding migrations.
3. Set `FUSION_CANONICAL_BACKEND=postgres` and `FUSION_DATABASE_TARGET=horizondb`. Supply a passwordless `FUSION_POSTGRES_DSN`. For existing standard PostgreSQL 15+ installations, the target is `postgres` (also the default), which uses the supplied libpq DSN directly.
4. Run the release image's readiness check against the deployment and complete [tenant acceptance](LIVE_ACCEPTANCE.md). For integration tests, point `FUSION_TEST_POSTGRES_DSN` at a disposable migrated database and run `python -m pytest tests/test_postgres_backend.py tests/test_postgres_graph.py -q`.

## Design and limitations
- Reuses existing bitemporal commit, batch, as-of, history, idempotency and outbox logic. Transaction-scoped advisory locks serialize writes by submission, including previously nonexistent slots.
- Uses existing UTC ISO-8601 text representation for compatibility with the original implementation. A future migration may use native `timestamptz` and range constraints after cross-backend contract tests.
- Application scope checks are not a substitute for a database RLS policy. Add tenant-specific roles/RLS before multi-tenant production use; review SQL privileges and schema ownership.
- In HorizonDB mode the connector requests an Entra token for each new physical connection using Azure Identity and requires a writable session with TLS hostname validation. It opens connections on demand. Size the cluster and watch connection pressure at production concurrency.
- Local PostgreSQL transaction, concurrency, rollback and graph RLS tests are included and executed; see the [recorded graph verification](../verification/GRAPH_PROJECTION_RESULTS.md). No Azure deployment, general migration runner, production load benchmark or tenant recovery validation is implied. Verify backup/restore, PITR, TLS, observability and failure recovery in the target tenant.
- This is **canonical relational storage**, not a deployed native RDF graph database or a full migration of the identity/audit/lineage registries.

## Decision
Use one PostgreSQL canonical transaction engine and derived PostgreSQL/RDF graph projections. Do not introduce a second writable source of truth. See `docs/DECISIONS.md` and the detailed graph ADR.
