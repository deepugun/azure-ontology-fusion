# Azure HorizonDB migration verification

November 23, 2026. The deployment target is Azure HorizonDB running PostgreSQL 17. Microsoft announced service GA on November 17. The checks below exercised portable database behavior and the application package. Live network, identity, failover and restore checks in the destination subscription are still pending. [Microsoft release notes](https://learn.microsoft.com/en-us/azure/horizondb/release-notes/release-notes) · [Tenant migration and acceptance](../docs/HORIZONDB_MIGRATION.md)

## Migration rehearsal

1. Applied migrations 002, 003 and 004 to an isolated PostgreSQL 16.16 source. The single synthetic submission included an approved document, Fabric evidence, a correction, delivered and pending outbox events, two graph generations, identity records and audit history.
2. Used PostgreSQL 17.12 tools to create a custom-format logical dump. Restored it into an empty PostgreSQL 17.12 database using `pg_restore --single-transaction --exit-on-error --no-owner --no-acl`. Applied fresh role grants on the target.
3. Compared row counts and row-content hashes in all 12 populated tables. All 172 rows matched, including 28 fact versions, 30 idempotency commands, 27 outbox events and 54 graph assertions. The active generation and both stored generations matched.
4. Queried the target as a restricted reader. The same three time slices returned limits of $2 million, $3 million and $2 million. The scoped traversal returned the same three nodes and two edges. Graph reads without a scope returned zero rows. The pending outbox set, approved identity link and audit chain also matched.

The fresh-schema, grants, dump, restore and table comparison commands in the runbook were also executed on an isolated PostgreSQL 17 instance using local authentication. A deliberately changed canonical field caused the digest comparison to fail on `of_slots`. The audit identity sequence state matched after restore.

## Connection checks

The application connector also ran against an isolated TLS-enabled PostgreSQL 17.12 writer with a temporary certificate authority and a synthetic credential. Two physical connections requested the documented database scope. psycopg 3.3.9 negotiated TLS 1.3, and a write transaction rolled back. An untrusted certificate authority and an incorrect token each caused login to fail. The test used PostgreSQL SCRAM to accept the synthetic password. A tenant run must verify the managed identity principal, Private Link DNS and the Azure service certificate. [HorizonDB Entra connection example](https://learn.microsoft.com/en-us/azure/horizondb/ai/vector-search-with-python#use-microsoft-entra-authentication)

## Application checks

Run `python scripts/verify.py --output .local/horizondb-verification` with `FUSION_TEST_POSTGRES_DSN` pointing to a **disposable** PostgreSQL 17 database with migration 002 applied. The suite covers fact approval, replay, concurrent projection rebuilds, scoped reads, ontology generation, API evaluations and release verification. The deployment preflight uses the production connector. Run it again inside the candidate Container App with the actual mapped identity. [Database runbook](../docs/HORIZONDB_MIGRATION.md) · [Tenant acceptance](../docs/LIVE_ACCEPTANCE.md)

The full gate passed on Python 3.12.14 and PostgreSQL 17.12 with **376 tests and 16 subtests passed**, zero skips and 20 warnings. All 25 offline chat-quality cases and nine defensive cases passed. Lint, compilation, wheel build, and the release fixture passed. The REST contract matched its checked-in OpenAPI document. The production image built successfully, imported the connector as its non-root user and exposed both database preflight modes.
