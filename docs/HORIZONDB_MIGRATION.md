# Deploy or migrate Ontology Fusion to Azure HorizonDB

Use **PostgreSQL 17** on Azure HorizonDB. Microsoft announced HorizonDB general availability in November 2026 and lists PostgreSQL 18 as preview. For a fresh database, follow steps 1–4, then run tenant acceptance. For an existing PostgreSQL database, prepare the cluster in steps 1–3, freeze in step 5 and restore in step 6. Apply the grants from step 4 after the restore, complete the reconciliation in step 6, then cut over in step 7. Keep one writable database for each deployment throughout the change. [Release notes](https://learn.microsoft.com/en-us/azure/horizondb/release-notes/release-notes) · [Version policy](https://learn.microsoft.com/en-us/azure/horizondb/overview/version-policy)

## 1. Create the cluster and choose recovery settings

1. In the Azure portal, create an **Azure HorizonDB** cluster and compute pool in the approved subscription and supported region. Select PostgreSQL 17. Size compute, connections and storage for peak canonical commits, graph rebuilds and retained generations. Record the region, cluster resource ID, pool and PostgreSQL version. [Create a cluster](https://learn.microsoft.com/en-us/azure/horizondb/configure-maintain/quickstart-create-cluster)
2. Choose availability zones, node count, encryption and backup redundancy at provisioning. Where zonal resilience is required, select zone-redundant placement with at least two nodes and verify their placement. At creation, choose whether to use geo-redundant backups or customer-managed encryption keys. The GA service permits only one of these two settings per cluster. Set backup retention to your recovery objective within the supported 1–35 days. Set a deletion lock according to your retention policy. [High availability and failover](https://learn.microsoft.com/en-us/azure/horizondb/high-availability/concepts-high-availability-failover) · [Backups](https://learn.microsoft.com/en-us/azure/horizondb/backup-restore/concepts-backup-restore)
3. Enable Microsoft Entra authentication and select an Entra administrator. Use this principal to bootstrap database access. Attach a user-assigned managed identity to each independently privileged workload, such as the API and graph worker. Record the **object ID** used to map its database principal, the **client ID** used by the workload and the exact PostgreSQL login name. Verify all identities belong to the cluster's tenant. [Configure Entra authentication](https://learn.microsoft.com/en-us/azure/horizondb/security/security-microsoft-entra-how-to-configure) · [Identity mapping](https://learn.microsoft.com/en-us/azure/horizondb/security/security-microsoft-entra-authentication#administrator-roles)

## 2. Establish a private, verified path to the writer

1. From the cluster's **Overview** or **Connect** page, copy its **read/write** hostname. The documented format is `<cluster>.rw.<cluster_id>.<region>.horizondb.azure.com`. Use the exact portal value, including the cluster ID, on port 5432. A read-only pool has a different hostname. The writer hostname survives in-cluster failover. [Connection endpoints](https://learn.microsoft.com/en-us/azure/horizondb/connectivity/concepts-connection-endpoints)
2. In the cluster's Networking settings, create and approve a private endpoint for the read/write subresource. Its group ID is the **cluster name**. A read-only pool has its own subresource and private endpoint. Integrate the writer endpoint with the `privatelink.horizondb.azure.com` private zone and link the zone to the client VNets. For custom or on-premises DNS, configure forwarding to the Azure private DNS resolution path. Once private connectivity is verified, disable public access for a private deployment. [Private endpoints and DNS](https://learn.microsoft.com/en-us/azure/horizondb/network/concepts-network-private-link)
3. Check resolution and TCP reachability from the Container Apps environment, migration runner and worker network. Compare the resolved address with the writer private endpoint NIC. Clients use the original writer hostname for TLS hostname verification. Install the currently documented Azure root CAs in a readable PEM bundle in each image. Confirm that `/etc/ssl/certs/ca-certificates.crt` contains those roots, or point `sslrootcert` to the actual bundle. Repeat the check when refreshing container base images or rotating CAs. [HorizonDB TLS and root certificates](https://learn.microsoft.com/en-us/azure/horizondb/security/security-tls-how-to-connect)

## 3. Map identities and configure the runtime

As the cluster's Entra administrator, create or map a distinct database login to each workload's managed identity and a separate migration login to its operator identity. Verify the Entra object ID, exact database role spelling and a successful token login as each principal. The HorizonDB authentication guide defines the administrator and supported identity types but does not specify a portable SQL signature for principal mapping. Use the supported mapping procedure for the provisioned cluster. Reserve table ownership for the migration role. [Entra administrator roles](https://learn.microsoft.com/en-us/azure/horizondb/security/security-microsoft-entra-authentication#administrator-roles) · [Database access control](https://learn.microsoft.com/en-us/azure/horizondb/security/security-access-control)

Set the following revision variables for each API, MCP and job process that uses the database. Use that workload's own mapped account. These shell assignments illustrate the deployment settings using values supplied by the operator.

```bash
: "${WRITER_FQDN:?copy the read/write FQDN from the cluster Overview}"
: "${DB_NAME:?set the target database}" "${DB_ROLE:?set the mapped database login}"
: "${IDENTITY_CLIENT_ID:?set the workload managed identity client ID}"
export FUSION_CANONICAL_BACKEND=postgres FUSION_DATABASE_TARGET=horizondb
export FUSION_CREDENTIAL_MODE=managed AZURE_MANAGED_IDENTITY_CLIENT_ID="$IDENTITY_CLIENT_ID"
export FUSION_POSTGRES_DSN="host=$WRITER_FQDN port=5432 dbname=$DB_NAME user='$DB_ROLE' sslmode=verify-full sslrootcert=/etc/ssl/certs/ca-certificates.crt"
```

The connector requests a token for `https://ossrdbms-aad.database.windows.net/.default` on each new physical connection, uses Azure Identity's token cache and requires a writable session. Keep tokens out of DSNs, manifests and logs. Existing standalone PostgreSQL installations use `FUSION_DATABASE_TARGET=postgres`. Configure the remaining storage, model, analyzer and API identity settings in the serving revision. [Microsoft's HorizonDB token example](https://learn.microsoft.com/en-us/azure/horizondb/ai/vector-search-with-python#use-microsoft-entra-authentication) · [Container App settings](AZURE_DEPLOYMENT.md#4-configure-the-candidate-revision)

For operator commands below, create protected libpq service entries for the source and destination. Use `DST='service=fusion_target'` and, for migration, `SRC='service=fusion_source'`. The target entry uses the same actual writer, port, TLS and CA with the **migration** login. For an interactive Azure CLI identity mapped to that login, this Bash wrapper supplies a current database token to one command at a time. Run without shell tracing. Use the source deployment's own authentication separately.

```bash
set -euo pipefail
umask 077
DST='service=fusion_target'
target() {
  local token
  token=$(az account get-access-token --scope https://ossrdbms-aad.database.windows.net/.default \
    --query accessToken -o tsv)
  test -n "$token"
  PGPASSWORD="$token" "$@"
}
target psql -X -v ON_ERROR_STOP=1 "$DST" -c \
  "SELECT current_database(), current_user, current_setting('server_version_num'), pg_is_in_recovery(), current_setting('transaction_read_only');"
```

Expect the intended database and migration login, major version 17, `false` recovery and `off` read-only. The service entries identify an existing database. For a new database, have the database administrator connect to the cluster's `postgres` maintenance database and run `CREATE DATABASE fusion OWNER fusion_migrator;`, substituting the approved database and migration role names.

## 4. Initialize a fresh database and grant access

For a fresh installation, the following example uses database `fusion`, schema `fusion`, migration owner `fusion_migrator`, API role `fusion_api` and worker role `fusion_graph`. Substitute the actual mapped, quoted role names where needed. As the migration owner, create the application schema. Apply only the migrations for the deployed modules. Set the trusted search path on **every** workload login since the application uses unqualified table names.

```bash
target psql -X -v ON_ERROR_STOP=1 "$DST" \
  -c 'CREATE SCHEMA fusion AUTHORIZATION fusion_migrator'
target psql -X -v ON_ERROR_STOP=1 --single-transaction "$DST" \
  -c 'SET LOCAL search_path = fusion' -f sql/002_postgresql_canonical_facts.sql
# Optional separate identity, audit and lineage modules
target psql -X -v ON_ERROR_STOP=1 --single-transaction "$DST" \
  -c 'SET LOCAL search_path = fusion' -f sql/003_postgresql_governance.sql
# Persistent graph, after migration 002
target psql -X -v ON_ERROR_STOP=1 --single-transaction "$DST" \
  -c 'SET LOCAL search_path = fusion' -f sql/004_postgresql_graph_projection.sql
```

For a restored database, retain its original trusted schema and ownership design. Apply only outstanding application migrations. Run the following example as principals authorized to change the named role defaults and grant database, schema and table access. Keep untrusted roles from creating objects in schemas on the search path. Omit graph grants when migration 004 is absent.

```sql
ALTER ROLE fusion_api IN DATABASE fusion SET search_path = fusion;
ALTER ROLE fusion_graph IN DATABASE fusion SET search_path = fusion;
GRANT CONNECT ON DATABASE fusion TO fusion_api, fusion_graph;
GRANT USAGE ON SCHEMA fusion TO fusion_api, fusion_graph;
GRANT SELECT, INSERT, UPDATE ON fusion.of_slots, fusion.of_versions, fusion.of_outbox TO fusion_api;
GRANT SELECT, INSERT ON fusion.of_commands TO fusion_api;
GRANT SELECT ON fusion.of_slots, fusion.of_versions TO fusion_graph;
GRANT SELECT ON fusion.of_graph_active, fusion.of_graph_generations,
  fusion.of_graph_nodes, fusion.of_graph_assertions TO fusion_api, fusion_graph;
GRANT INSERT ON fusion.of_graph_generations, fusion.of_graph_nodes,
  fusion.of_graph_assertions, fusion.of_graph_active TO fusion_graph;
GRANT UPDATE ON fusion.of_graph_active TO fusion_graph;
```

If the API executes authorized graph rebuild requests directly, give its login the same graph INSERT and active-pointer UPDATE rights. A separate outbox dispatcher needs SELECT and UPDATE on `of_outbox`; a separately deployed read-only MCP identity needs SELECT on the tables its tools read. Grant optional governance module rights only to their operators. Verify each effective runtime role is a nonowner without `BYPASSRLS`, DDL or TRUNCATE. Migration 004 enables and forces RLS on all four graph tables. Canonical and governance tables require trusted application access and a separate tenant isolation review. [Graph duties and validation](graph/OPERATIONS.md#role-responsibilities)

## 5. Rehearse and freeze the source

1. Inventory the source version, encoding, locale/collation, schema names, extensions, indexes, policies, sequences, roles, grants and dependencies outside the application schema. Inventory all retained tenants and submissions, active and historical graph generations, approved ontology digests, Blob evidence, Service Bus routes and pending/delivered outbox events. Logical PostgreSQL backups cover database objects and rows. Back up or verify retention of Blob/OneLake artifacts and messaging configuration separately.
2. Practice a full restore and comparison against an **empty**, isolated target. Use PostgreSQL 17 client utilities for a supported source at or below 17. Test extension availability and target collation. Rehearse the reverse restore with the intended rollback database version. Retain an independently restorable source backup. Record measured outage and restore durations. [Microsoft dump/restore guide](https://learn.microsoft.com/en-us/azure/horizondb/migrate/how-to-migrate-dump-restore)
3. Before the final copy, enter maintenance mode. Drain in-flight requests, disable mutation routes at all origins, and stop API writers, MCP mutations if enabled, schedulers, dispatchers, graph workers, importers and any interactive database writers. Fence source write access, including existing sessions. Pause queue consumers and record broker checkpoints separately from database `delivered_at` markers. Pause other processes that mutate evidence or outbox state. Record the freeze time in UTC. Source reads may continue only where the operation has no side effects.
4. Use a controlled migration/export identity with visibility of **every** retained row on the source and on the target for reconciliation. Forced graph RLS applies to table owners. Use an authorized full-visibility backup identity and verify its privileges and the expected scope inventory. Leave `pg_dump` row-security checks enabled in their default fail-on-filter mode. Keep runtime roles restricted throughout.

## 6. Restore and reconcile

The following commands copy **one dedicated application schema** and require a newly created target database with matching encoding/collation. Use the original schema name, for example `fusion`. For a shared schema such as `public`, review the approved application objects and dependencies with the DBA and construct a dedicated dump/restore list before using this procedure. Include owned sequences, indexes, constraints, policies, and inactive graph generations. Other schemas and cluster-wide role definitions require separate migration decisions.

```bash
SRC='service=fusion_source'
: "${APP_SCHEMA:?set the original dedicated schema name}"
: "${EVIDENCE:?set a new protected evidence directory}"
mkdir -m 700 "$EVIDENCE"
pg_dump --dbname="$SRC" --format=custom --no-acl --strict-names \
  --schema="$APP_SCHEMA" --file="$EVIDENCE/fusion.dump"
pg_restore --list "$EVIDENCE/fusion.dump" > "$EVIDENCE/archive.list"
sha256sum "$EVIDENCE/fusion.dump" > "$EVIDENCE/archive.sha256"
# Inspect the archive list and restore under the designated migration owner.
target pg_restore --dbname="$DST" --exit-on-error --single-transaction \
  --no-owner --no-acl "$EVIDENCE/fusion.dump"
```

Restore with writers still stopped. Protect the dump as production data. Reapply the reviewed role grants and search paths from step 4. Verify the target object's owner and each policy against the source baseline. Check index validity, foreign-key validation and sequence state, including `last_value` and `is_called` of the optional audit identity sequence identified by `pg_get_serial_sequence`. Preserve active pointers, historical versions and idempotency records.

Compare **all rows**, including timestamps, hashes and embedded JSON. The following Bash function emits a SHA-256 digest per application table, ordering stable UTF-8 row representations with the C collation. It sends rows directly to the hash process. The source and target must remain frozen, and both comparison identities must be able to read all rows with row filtering disabled. The first argument is a libpq service, followed by an optional command wrapper such as `target`. Review the list of `of_` tables against the inventory; include any additional approved application tables in the same comparison.

```bash
fingerprints() {
  local service=$1 tables table digest
  shift
  tables=$("$@" psql -XqAt -v ON_ERROR_STOP=1 -v sch="$APP_SCHEMA" "$service" <<'SQL'
SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = :'sch' AND c.relkind = 'r' AND left(c.relname, 3) = 'of_'
ORDER BY c.relname COLLATE "C";
SQL
  )
  test -n "$tables"
  while IFS= read -r table; do
    digest=$("$@" psql -XqAt -v ON_ERROR_STOP=1 -v sch="$APP_SCHEMA" -v tab="$table" "$service" <<'SQL' | sha256sum
SET row_security = off;
SET timezone = 'UTC';
SET datestyle = 'ISO, YMD';
SET extra_float_digits = 3;
SET client_encoding = 'UTF8';
COPY (SELECT to_jsonb(t)::text FROM :"sch".:"tab" t
      ORDER BY to_jsonb(t)::text COLLATE "C") TO STDOUT;
SQL
    )
    printf '%s %s\n' "$table" "${digest%% *}"
  done <<< "$tables"
}
fingerprints "$SRC" > "$EVIDENCE/source.sha256"
fingerprints "$DST" target > "$EVIDENCE/target.sha256"
diff -u "$EVIDENCE/source.sha256" "$EVIDENCE/target.sha256"
```

Compare per-scope counts for slots, versions, commands, outbox states and graph generations against your inventory. Compare a known submission at both valid and recorded times, including an old fact before correction. Check representative history, version IDs, canonical/evidence hashes and graph snapshot/neighbor content using a low-privilege caller; check cross-tenant denial too. Investigate every difference before opening writes. Restore tests on standard PostgreSQL and the tenant acceptance run cover different evidence. [Repository migration verification](../verification/HORIZONDB_RESULTS.md) · [Tenant acceptance](LIVE_ACCEPTANCE.md)

## 7. Cut over or roll back

1. With the source fenced, stage the HorizonDB-backed revision with zero public traffic. Reconfigure every database consumer, including MCP, outbox dispatchers and graph workers. Verify `python /app/scripts/check_azure_readiness.py --knowledge-base "$KB" --graph` in the API revision; omit `--graph` when graphs are disabled. Verify reads, release digest and expected identities through the restricted origin. Readiness checks the connection, schema, privileges and graph read policies. From the graph worker, run the same command with `--graph-writer` in place of `--graph` using its own managed identity. For an API that handles synchronous rebuilds, run both role checks separately under its own login. Confirm a real scoped rebuild after the decision to write to the target.
2. If validation fails **before any target-side write**, discard or isolate the target revision, restore the recorded source configuration and queue checkpoints, verify source state and reopen the source. A graph rebuild, dispatcher change or acceptance commit counts as a target write. Keep the freeze in force until the choice of writer is confirmed.
3. On approval, keep the source read-only. Route the serving workloads to the new writer together, enable target writes, resume the correctly scoped queue consumers and allow idempotent processing of recorded pending events. Use a dedicated acceptance submission to exercise exact-digest approval, outbox replay, both time dimensions and graph freshness. Verify results through APIM. Compare archived evidence and ledger entries. Never split writes between the source and destination during a traffic canary. [Azure rollout](AZURE_DEPLOYMENT.md#6-promote-or-roll-back) · [Acceptance record](LIVE_ACCEPTANCE.md#acceptance-record-template)
4. If **target writes have occurred**, freeze and drain all writers and consumers again. Record the last accepted submission, version/command/event IDs, pending and delivered events, model release, artifact hashes and broker checkpoints. Preserve both databases and the failed revision. Reconcile the new target writes, including corrections, audit/lineage, graph pointers and acknowledged messages. Prefer routing a compatible application revision to the **same HorizonDB writer** after checking its connection settings and schema compatibility.
5. If the database must move back, restore the **latest authoritative HorizonDB state** into a fresh compatible rollback database using the rehearsed reverse path, or apply a separately tested idempotent journal replay. Include imported rows, identity sequences, ancillary writes and artifacts and reconcile against the frozen HorizonDB state using step 6. Test broker replay, read authorization, old as-of answers and new approvals. Resume one writer only after the change owner accepts the reconciliation. Keep the original and target snapshots through the rollback and retention windows. An older writer or a pre-cutover snapshot on its own loses accepted changes.

## Verify ongoing recovery and operations

- Restore to a new isolated cluster at a selected UTC time within backup retention. Check its new writer DNS, TLS, identities, schema grants, RLS, canonical history, evidence versions and broker/outbox alignment. Rebuild stale projections and compare retained historical manifests. Record observed RPO/RTO, including endpoint and application recovery. [Point-in-time restore](https://learn.microsoft.com/en-us/azure/horizondb/backup-restore/how-to-restore-custom-restore-point)
- Drill a planned failover, including transactions in flight and new token-authenticated connections. Verify the same writer FQDN reaches a writable session, a retried command returns its original result and each committed outbox event eventually reaches the configured sink. Measure interruption and recovery. [High availability](https://learn.microsoft.com/en-us/azure/horizondb/high-availability/concepts-high-availability-failover)
- In the cluster's **Monitoring → Diagnostic settings**, route the approved PostgreSQL server log category to the existing Log Analytics workspace. Set workspace retention and access for your data. Trigger an approved synthetic database event and confirm arrival with `HorizonDBServerLogs | where _ResourceId =~ "<cluster-resource-id>" | where TimeGenerated > ago(1h) | count`. Use Application Insights for application traces and the application's approval records for steward decisions. Enable query-text capture only after reviewing its data exposure. [Configure HorizonDB resource logs](https://learn.microsoft.com/en-us/azure/horizondb/monitor/how-to-configure-and-access-logs)
- Configure Azure Monitor alerts for connection failures/saturation, CPU, storage and query latency where available. Track application commit retries, oldest pending outbox event, queue backlog, graph staleness and rebuild duration. Restrict access to SQL text, logs, backup archives and evidence. Record thresholds, on-call owner and alert delivery against the workload's objectives. [HorizonDB monitoring](https://learn.microsoft.com/en-us/azure/horizondb/monitor/concepts-monitoring) · [Graph telemetry](graph/OPERATIONS.md#9-operational-telemetry-and-initial-acceptance-targets)
