# Operating the PostgreSQL graph projection

For an existing deployment with the canonical and graph schemas applied, start with [the scoped rebuild and query sequence](#5-rebuild-and-query-the-deployed-graph). For the transactional guarantees and historical test results, see the [design](GRAPH_PROJECTION_DESIGN.md) and [verification record](../../verification/GRAPH_PROJECTION_RESULTS.md).

## 1. Start with the appropriate execution mode

| Mode | Database | Source extraction / integrations | Purpose |
| --- | --- | --- | --- |
| Existing local demo | SQLite fixture | Deterministic sample fixtures | Learn the complete original application flow |
| New PostgreSQL rehearsal | Explicit disposable PostgreSQL database | Same deterministic document and Fabric fixtures | Exercise actual PostgreSQL transactions and graph queries |
| Configured live application | Existing Azure PostgreSQL | Configured Azure/Fabric services and Entra identity | Tenant-backed acceptance and operation |

The PostgreSQL rehearsal creates and removes a random application schema. It does not provision a server, database, Azure resource, or database role. The RLS integration test creates a temporary role when the test connection has CREATEROLE; otherwise that case explicitly skips. Use an isolated test database with suitable test privileges.

No real credentials belong in source control, shell transcripts retained for review, screenshots, or test reports.

## 2. Install the locked application

From the repository root, using Python 3.12 or later:

~~~bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
~~~

The lock includes the PostgreSQL driver and existing Azure/test dependencies. PostgreSQL itself must already be available. There is no application dependency on the test environment's temporary PostgreSQL binary distribution.

The ODBC client dependency is retained for the optional Fabric SQL source reader. It does not reintroduce Azure SQL as the canonical database.

## 3. Run the single-submission PostgreSQL rehearsal

Set FUSION_TEST_POSTGRES_DSN through your approved local secret/configuration mechanism to an explicitly disposable PostgreSQL database. The script refuses to assume a default database.

~~~bash
python scripts/demo_postgres_graph.py \
  --acknowledge-test-database \
  --output .local/postgres-graph-demo
~~~

The flag acknowledges the script's temporary schema creation and cleanup. No additional confirmation is required within the script.

The report identifies the PostgreSQL server version, one sample, 26 pre-correction and 28 post-correction versions, temporal answers, stale rejection, duplicate generation reuse, the three-entity/two-relationship neighborhood, and RDF round-trip verification. It states that extraction and Fabric inputs are fixtures and no live cloud service was called.

Inspect:

- report.json: actual outcomes and limits.
- snapshots.json: assertion IDs, both times, qualifiers, values and evidence.
- neighborhood.json: entity IRIs and supporting canonical version IDs.
- history.nq: portable RDF history, using named graphs.

A prior report is not evidence of a new execution. Use a fresh output directory when recording another run.

## 4. Apply application schemas to the existing database

For Azure HorizonDB, use the PostgreSQL 17 writer for both graph reads and rebuilds. Copy its read/write FQDN from cluster Overview, map the workload identities and apply the database grants. The [database runbook](../HORIZONDB_MIGRATION.md) covers private DNS, TLS roots, scoped restore checks and cutover.

Use your migration identity and normal change process:

1. Apply sql/002_postgresql_canonical_facts.sql if canonical tables do not yet exist.
2. Apply sql/004_postgresql_graph_projection.sql transactionally.
3. Apply sql/003_postgresql_governance.sql only if operating the optional governance modules; it is not a graph dependency.
4. Verify runtime grants and fixed trusted search_path.
5. Verify RLS with the actual nonowner, nonbypass runtime role.
6. Run a scoped rebuild and compare results with canonical facts.

Example using an environment-provided libpq connection configuration:

~~~bash
psql --set=ON_ERROR_STOP=1 --single-transaction \
  --file=sql/004_postgresql_graph_projection.sql
~~~

Do not apply the historical sql/001_canonical_facts.sql to PostgreSQL. That file describes the superseded Azure SQL backend, which is not selected by the current live runtime.

Migration 004 adds tables, indexes, constraints and policies. It does not migrate existing production facts between databases, create roles, grant permissions, or act as a general migration framework. Back up and review application DDL according to the existing environment.

### Role responsibilities

| Role | Needed access | Avoid |
| --- | --- | --- |
| Migration | Application DDL under approved change control | Interactive use by application requests |
| Canonical writer | Existing canonical DML and scoped locking | Graph history edits |
| Graph writer | SELECT canonical; SELECT/INSERT new graph tables; UPDATE active pointer | Canonical UPDATE, graph assertion UPDATE/DELETE, DDL |
| Graph reader | SELECT required canonical and graph tables for strict checks | Writes, TRUNCATE, BYPASSRLS, arbitrary user SQL |
| Retention operator | Approved deletion of inactive generations | Deleting active or held generations |

In the API revision, run `python /app/scripts/check_azure_readiness.py --knowledge-base "$KB" --graph`. Run the same command with `--graph-writer` from the projection worker under its own identity. For an API that also rebuilds graphs, check both modes separately and exercise an authorized rebuild.

Assign these roles during deployment. The graph reader's canonical SELECT rights make trusted application authorization essential; canonical RLS has not been retrofitted by migration 004.

## 5. Rebuild and query the deployed graph

Set `API` to the HTTPS REST gateway ending in `/ontology-fusion/v1`, `KB` and `SUBMISSION` to the authorized scope, and `VALID_AT` and `KNOWN_AT` to timezone-aware timestamps for approved facts. Use the protected `READ_HEADER` and `INGEST_HEADER` files for the appropriate callers. [Gateway authentication](../API_WORKFLOW.md)

~~~bash
GRAPH="$API/knowledge/$KB/submissions/$SUBMISSION/graph"
curl --fail-with-body -sS -H "@$INGEST_HEADER" --data-binary '' "$GRAPH/rebuild"
curl --fail-with-body -sS -H "@$READ_HEADER" --get \
  --data-urlencode "valid_at=$VALID_AT" --data-urlencode "known_at=$KNOWN_AT" \
  "$GRAPH/snapshot" > snapshot.json
jq -r '.assertions[] | select(.kind == "relationship") | [.subject_iri,.predicate_iri,.version_id] | @tsv' snapshot.json
~~~

Choose one listed subject as `ENTITY_IRI` and its relationship as `PREDICATE_IRI`. Query outgoing edges at the same two clocks and compare their supporting canonical version IDs with the snapshot.

~~~bash
curl --fail-with-body -sS -H "@$READ_HEADER" --get \
  --data-urlencode "start_iri=$ENTITY_IRI" --data-urlencode "predicate=$PREDICATE_IRI" \
  --data-urlencode "valid_at=$VALID_AT" --data-urlencode "known_at=$KNOWN_AT" \
  --data-urlencode 'max_depth=1' "$GRAPH/neighbors"
~~~

Rebuild requires `Knowledge.Ingest`. Both reads require `Knowledge.Read`. A stale generation returns 409 and a missing one returns 404. The live CLI exposes the same operations as `graph-rebuild`, `graph-snapshot` and `graph-neighbors`. MCP exposes `graph_snapshot` and `graph_neighbors`. Chat accepts a `graph_query` using the selected entity and approved predicates. [Graph feature](../features/f013-postgresql-graph-projection.md)

## 6. Select the PostgreSQL Service Bus target

The existing worker retains RDF export as its default. Opt into the new target explicitly after applying migration 004:

~~~bash
ontology-fusion --live dispatch \
  --knowledge-base insurance --submission-id submission-001

ontology-fusion --live worker-once \
  --knowledge-base insurance --submission-id submission-001 \
  --projection postgres
~~~

Using --projection rdf preserves the existing immutable RDF artifact export.

A single consumed queue message is not a fan-out mechanism. If both projection targets need their own delivery lifecycle, use separately configured subscriptions/queues or a deliberately composed worker that retries all required idempotent sinks. This delivery does not provision messaging topology or imply that two consumers of one queue will each receive every event.

The supplied CLI worker authorizes exactly its selected scope. Its queue must therefore be routed to that scope: a legitimate event for a different scope on the same queue would fail the worker's scope validation and be dead-lettered. A shared multi-scope deployment needs an independently authorized scope router or appropriate existing subscription/routing boundaries; that topology is not automatically supplied here.

Graph persistence and RDF export may also be invoked separately. A PostgreSQL projection commit does not automatically write a new Blob/OneLake artifact.

## 7. Verification commands

With FUSION_TEST_POSTGRES_DSN configured to the disposable test database:

~~~bash
python -m pytest -q tests/test_postgres_graph.py
python scripts/verify.py --output .local/verification-graph
~~~

The complete gate runs lint, compilation, pytest, a wheel build, a fresh single-submission rehearsal and the offline API evaluation. Compare the graph read with the approved versions and time coordinates from that submission. [Evaluation procedure](../evals/API_EVALUATION.md) The PostgreSQL integration suite uses isolated schemas. The older test_postgres_backend.py expects migration 002 in the test database's configured default schema.

Without the DSN, PostgreSQL integration cases skip explicitly. Do not count skipped cases as PostgreSQL verification.

The graph diagram is generated separately:

~~~bash
python scripts/render_graph_architecture.py
~~~

Its documentation-only dependencies are ReportLab and the Poppler pdftoppm executable. They are not needed by the service or included as runtime application dependencies. See the generator's help for its output directory.

## 8. Troubleshooting by invariant

| Symptom | Interpretation | Action |
| --- | --- | --- |
| ProjectionMissing | No active complete generation for this authorized scope | Rebuild that scope |
| StaleProjection | Canonical source, ontology bundle, or projector contract changed | Rebuild; inspect source/release changes |
| ProjectionIntegrityError | Source or cache violates supported contract | Preserve evidence; repair through approved workflow |
| ProjectionLimitExceeded | A configured source or response budget would be exceeded | Narrow query; review scope size; do not silently raise limits |
| Lock timeout | Another canonical write or projection holds the scope lock | Inspect safe metadata / pg_locks; retry with bounded policy |
| PermissionError before SQL | Independent scope authorization rejected | Correct authorization; do not change tenant arguments to bypass it |
| RLS returns no rows | Missing/wrong transaction scope or insufficient runtime privileges | Check authenticated binding and role; do not disable RLS |
| Ontology version mismatch | v1 cannot combine the historical release labels | Review explicit migration / multi-release plan |
| Duplicate target relationships | Canonical history contains distinct target slots | Use canonical relationship correction design; never delete a projected edge by hand |
| Large retained history | Full immutable generations accumulate | Apply approved inactive-generation retention procedure |

Database exception details can contain source or configuration information. Expose stable error categories to clients and retain sensitive diagnostic detail only in an appropriately controlled operator context.

## 9. Operational telemetry and initial acceptance targets

Recommended safe telemetry fields are trace_id, scope hash, event ID, generation ID, projector version, source counts, duration, lock wait class, retry count, stale-read count and failure category.

Define measured objectives with the real workload. Useful metrics include:

- Time from canonical approval to a matching active generation.
- Age and count of undelivered outbox events.
- Rebuild success / retry / permanent failure rates.
- Strict-query stale / missing / budget failure rates.
- Rebuild lock-hold duration and canonical write wait.
- Projection rows and bytes retained per scope and generation.
- Reconciliation mismatches and evidence retrieval failures.

The delivery specifies these metrics but does not claim that Azure Monitor dashboards or alert rules are deployed. Per-statement SQL timeouts do not guarantee an end-to-end request deadline.

## 10. Recovery and retention

After database restore, compare canonical state with active projection manifests and rebuild any missing or stale scope. Compare retained historical generations and legal holds against the source inventory before releasing it. Use the [HorizonDB cutover and rollback gates](../HORIZONDB_MIGRATION.md#7-cut-over-or-roll-back) to coordinate the API, graph jobs and outbox consumers around one writer. Restored broker checkpoints and the database may represent different moments; replay must remain idempotent.

For retention, keep the active generation, any generation referenced by retained audit evidence, and legally held records. Delete only inactive, unreferenced generations in a controlled transaction. The foreign key prevents deleting an actively referenced generation; it does not decide the business retention policy.

Canonical history and evidence may have different retention obligations. Deleting graph caches does not erase the canonical fact or original PDF. Approved erasure must address all affected databases, artifacts, exports, caches, audit obligations and backups under the organization's policy.

No automated pruning, cross-region failover drill, production data migration, or comprehensive erasure workflow is implemented by this graph addition.

