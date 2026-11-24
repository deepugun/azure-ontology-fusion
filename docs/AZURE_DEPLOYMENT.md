# Deploy the live API to Azure Container Apps

This runbook updates one **existing** Container App with HTTPS ingress, an existing Azure Container Registry (ACR), managed identity, Key Vault, Blob container, Azure HorizonDB writer, Content Understanding analyzer and Azure OpenAI deployment. It assumes Bash, Python 3, jq, Docker Buildx, Azure CLI with the Container Apps extension, and access to the existing deployment definition. Run commands from the repository root in your release environment.

For a new database or a move from an existing PostgreSQL writer, complete the database preparation and cutover gates first. PostgreSQL 17 is the HorizonDB production target. [HorizonDB migration and recovery](HORIZONDB_MIGRATION.md)

Azure API Management is the client entry point. Restrict both REST and MCP origins to the gateway network and approved operations sources. Use the private origin hostname for revision checks from that network. After promotion, repeat the authenticated release check through the gateway. [REST gateway deployment](APIM_DEPLOYMENT.md) · [MCP gateway deployment](APIM_MCP.md)

## 1. Identify the target and the rollback revision

Set `RG`, `APP`, `ACR`, `IDENTITY_ID` (the existing user-assigned identity resource ID), `KB`, and `APPROVED_RELEASE` (the local directory produced by the authenticated steward release process). Select the intended Azure subscription in the CLI. Record the current ingress, revision mode and traffic weights.

```bash
az account show --query '{subscription:id,tenant:tenantId}' -o json
az containerapp show -g "$RG" -n "$APP" \
  --query '{mode:properties.configuration.activeRevisionsMode,ingress:properties.configuration.ingress}' -o json
az containerapp revision list -g "$RG" -n "$APP" \
  --query '[].{revision:name,active:properties.active,health:properties.healthState}' -o table
```

For the single-serving-revision example below, set `OLD` to the actual healthy serving revision. Enable multiple revisions and pin traffic to that named revision **before** introducing a new image. For a split deployment, preserve each current named revision and its weight in the ingress traffic configuration. Keep this routing map for rollback. [Revision management](https://learn.microsoft.com/en-us/azure/container-apps/revisions-manage) · [Traffic weights](https://learn.microsoft.com/en-us/azure/container-apps/traffic-splitting)

```bash
az containerapp revision set-mode -g "$RG" -n "$APP" --mode multiple
az containerapp ingress traffic set -g "$RG" -n "$APP" --revision-weight "$OLD=100"
```

## 2. Prepare application data and identities

| Principal | Access to verify |
| --- | --- |
| Release operator | Push the application repository in ACR, update this Container App, inspect revisions and change traffic. |
| Container App user-assigned identity | Pull the image from ACR. Use `AcrPull` for registry-wide RBAC or `Container Registry Repository Reader` for an ABAC-enabled registry. Read the referenced Key Vault secrets. Configure the identity both on the app and in its registry settings. |
| Application managed identity | Read/write artifacts in the target Blob container (for example, Storage Blob Data Contributor at container scope). Grant analyzer invocation/result-read access on the configured Content Understanding resource and model inference access on the configured Azure OpenAI resource. Reserve analyzer administration for the setup principal. |
| Database migration identity | Apply [canonical schema 002](../sql/002_postgresql_canonical_facts.sql) and [graph schema 004](../sql/004_postgresql_graph_projection.sql) if serving persistent graph queries. Schema 003 is for the separate governance components. Record the target database and search path. |
| PostgreSQL runtime role | Use the approved DSN for a non-owner login, schema usage, and the table privileges required for canonical reads, writes and outbox. Grant graph reads to API replicas serving graph requests. Grant graph writes to the graph rebuild worker and to an API identity that executes authorized rebuilds. Check network access, TLS trust, grants and graph row-level security with the actual runtime role. |
| Calling Entra identities | Issue v2 access tokens for the API audience. Assign `Knowledge.Read`, `Knowledge.Ingest`, `Fact.Approver` and `Ontology.Steward` according to each caller's responsibilities. Map the caller's Entra object ID to approved knowledge bases in `KNOWLEDGE_ACCESS_JSON`. The serving runtime loads one ontology release. Align those grants with its approved scope. |

Check that the app environment can resolve/reach ACR, Key Vault, Blob, PostgreSQL, the model and analyzer endpoints, and Entra signing keys. For private endpoints, use a smoke-test host that shares the applicable network path. For HorizonDB, map each workload identity to a database login. The application obtains a database access token at connection time. [Managed identity image pulls](https://learn.microsoft.com/en-us/azure/container-apps/managed-identity-image-pull) · [PostgreSQL setup](POSTGRESQL_ONLY.md)

## 3. Build and push a revision with its approved ontology

Check the steward's manifest against your release record, including tenant, knowledge base, reviewer, decision and exact SHA-256 digest. Package the five release files in a thin image layer. This binds the exact ontology and application to the same deployable image and rollback unit. Use a fresh tag for each release. Where an existing Azure Files mount already distributes steward-approved releases, you can push the base image directly, mount that release directory read-only, and set `FUSION_ONTOLOGY_DIR` to its immutable path.

```bash
set -euo pipefail
REGISTRY=$(az acr show -n "$ACR" --query loginServer -o tsv)
IDENTITY_CLIENT_ID=$(az identity show --ids "$IDENTITY_ID" --query clientId -o tsv)
COMMIT=$(git rev-parse --short=12 HEAD)
DIGEST=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["sha256"])' "$APPROVED_RELEASE/manifest.json")
TAG="$COMMIT-${DIGEST:0:12}"
REPO=ontology-fusion/api
az acr login -n "$ACR"

# Build from a clean checkout of the release commit.
docker buildx build --platform linux/amd64 --load -t "ontology-fusion-base:$TAG" .
STAGE=$(mktemp -d)
mkdir "$STAGE/release"
for file in ontology.ttl profile.json manifest.json extraction.schema.json shapes.ttl; do
  install -m 0444 "$APPROVED_RELEASE/$file" "$STAGE/release/$file"
done
cat > "$STAGE/Dockerfile" <<'DOCKERFILE'
ARG BASE
FROM ${BASE}
COPY --chown=10001:10001 release/ /app/ontology/release/
DOCKERFILE
# The default Docker builder can use the base image loaded into the local engine.
docker buildx build --builder default --platform linux/amd64 --load \
  --build-arg "BASE=ontology-fusion-base:$TAG" -t "$REGISTRY/$REPO:$TAG" "$STAGE"
docker push "$REGISTRY/$REPO:$TAG"
IMAGE_SHA=$(az acr repository show -n "$ACR" --image "$REPO:$TAG" --query digest -o tsv)
IMAGE="$REGISTRY/$REPO@$IMAGE_SHA"
```

Record `IMAGE`, the full Git commit and the ontology digest in the release record. The image serves HTTP on port 8000 as UID 10001, reads the release from `/app/ontology/release`, and uses `/tmp/fusion` for writable scratch space. Use the standard image command to start the live API.

## 4. Configure the candidate revision

The examples below use an existing user-assigned identity. For Key Vault references, the Container App must already be permitted to read the secret using that identity. Use a **new revision-specific secret name** and a **versioned** Key Vault secret URI for credentials that change across releases. Referencing different secret names keeps the previous revision's configuration available for rollback. [Key Vault references](https://learn.microsoft.com/en-us/azure/container-apps/manage-secrets)

```bash
az containerapp identity assign -g "$RG" -n "$APP" --user-assigned "$IDENTITY_ID" -o none
az containerapp registry set -g "$RG" -n "$APP" --server "$REGISTRY" \
  --identity "$IDENTITY_ID" -o none
```

HorizonDB uses a passwordless DSN in the revision settings below. An existing password-based PostgreSQL deployment can retain a revision-specific Key Vault reference to its DSN. For that configuration only, run the following with the specific secret version in `PG_DSN_VERSIONED_URI`.

```bash
PG_VERSION=${PG_DSN_VERSIONED_URI##*/}
PG_SECRET="pgdsn-${PG_VERSION:0:12}"
az containerapp secret set -g "$RG" -n "$APP" --secrets \
  "$PG_SECRET=keyvaultref:$PG_DSN_VERSIONED_URI,identityref:$IDENTITY_ID" -o none
```

Set the following revision environment variables in your existing Container App deployment definition. Use the actual tenant values and merge into its existing container, registry, identity, secret references, scale, traffic and networking configuration.

| Revision environment variable | Value |
| --- | --- |
| `FUSION_CREDENTIAL_MODE`, `AZURE_MANAGED_IDENTITY_CLIENT_ID` | `managed`, the actual `IDENTITY_CLIENT_ID` |
| `ENTRA_TENANT_ID`, `ENTRA_API_AUDIENCE`, `KNOWLEDGE_ACCESS_JSON` | Tenant UUID, expected access token audience, JSON object mapping Entra caller object IDs to lists of knowledge bases |
| `FUSION_ONTOLOGY_DIR`, `FUSION_CANONICAL_BACKEND` | `/app/ontology/release`, `postgres` |
| `FUSION_DATABASE_TARGET` | `horizondb` for Azure HorizonDB. Existing standard PostgreSQL revisions retain `postgres`. |
| `FUSION_POSTGRES_DSN` | For HorizonDB, use `host=<writer FQDN> port=5432 dbname=<database> user=<mapped role> sslmode=verify-full sslrootcert=/etc/ssl/certs/ca-certificates.crt`. Copy the **read/write** FQDN from cluster Overview and install the trusted roots in the image. Existing password-based PostgreSQL deployments use their versioned secret reference. |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | To enable telemetry, set the Application Insights destination on the API and MCP revisions and on each enabled dispatcher or projection worker job. Start a new revision or job execution after changing it. [Verify telemetry delivery](OPERATIONS.md#trace-a-submission-across-azure-services) |
| `AZURE_STORAGE_ACCOUNT_URL`, `AZURE_STORAGE_CONTAINER` | Blob account endpoint and existing archive container |
| `CONTENT_UNDERSTANDING_ENDPOINT`, `CONTENT_UNDERSTANDING_ANALYZER_ID` | Resource endpoint and ID of the already configured analyzer |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT` | Resource endpoint and existing structured-output deployment |

Set `properties.template.revisionSuffix` to a unique lower-case release identifier and the API container's `image` to `IMAGE` by digest. Retain existing ingress visibility, TLS settings and custom domains, and set `properties.configuration.ingress.targetPort` to `8000`. Preserve the old named revision traffic weights from step 1. Keep application auth enabled on protected routes. Set HTTP probes on the API **container** under `properties.template.containers[].probes`. [Container Apps health probes](https://learn.microsoft.com/en-us/azure/container-apps/health-probes)

```yaml
probes:
  - type: Startup
    httpGet: {path: /healthz, port: 8000, scheme: HTTP}
    periodSeconds: 5
    failureThreshold: 30
  - type: Readiness
    httpGet: {path: /healthz, port: 8000, scheme: HTTP}
    periodSeconds: 10
    failureThreshold: 3
  - type: Liveness
    httpGet: {path: /healthz, port: 8000, scheme: HTTP}
    periodSeconds: 30
    failureThreshold: 3
```

Apply the **complete** Container App YAML from your release process after substituting the values above. `RELEASE_SPEC` is the path to that definition. Raw credentials belong in Key Vault. Additional workload-specific settings are listed in the [configuration template](../.env.example).

```bash
az containerapp update -g "$RG" -n "$APP" --yaml "$RELEASE_SPEC" -o none
NEW=$(az containerapp show -g "$RG" -n "$APP" --query properties.latestRevisionName -o tsv)
az containerapp revision show -g "$RG" -n "$APP" --revision "$NEW" \
  --query '{health:properties.healthState,image:properties.template.containers[0].image,url:properties.fqdn}' -o json
```

Match the candidate name and image digest to the release record, and confirm the previous revision still carries production traffic.

## 5. Check the candidate before promoting traffic

From a shell in the candidate container, run `python /app/scripts/check_azure_readiness.py --knowledge-base "$KB"` with the intended KB value. Add `--graph` if deploying persistent graph reads. Run a separate `--graph-writer` preflight with the projection worker's identity, and with the API identity if it serves synchronous rebuilds. The command uses the running configuration and database role. Retain its checks and exit code. Probe health establishes process availability. A live acceptance run establishes identity, analyzer and model access, persistence, and readiness for your workload.

From a host that can reach the revision-specific hostname, set `READ_HEADER` to a protected header file containing a fresh `Authorization: Bearer …` header for an approved reader. Use `INGEST_HEADER` for a scoped ingestion identity. Keep these short-lived files outside the repository in an access-controlled temporary directory. Set `ACCEPTANCE_SUBMISSION` to a dedicated submission ID unique to this acceptance run so ingestion performs the provider calls.

```bash
URL="https://$(az containerapp revision show -g "$RG" -n "$APP" --revision "$NEW" --query properties.fqdn -o tsv)"
curl --fail --silent --show-error "$URL/openapi.json" | jq -es '.[0] == .[1]' deploy/apim/openapi.json -
curl --fail --silent --show-error "$URL/healthz" | jq -e '.mode == "azure"'
test "$(curl -sS -o /dev/null -w '%{http_code}' "$URL/ontology/$KB")" = 401
curl --fail --silent --show-error -H "@$READ_HEADER" "$URL/ontology/$KB" \
  | jq -e --arg digest "$DIGEST" '.sha256 == $digest'
RESULT=$(mktemp)
curl --fail --silent --show-error -H "@$INGEST_HEADER" -H 'Content-Type: application/pdf' \
  -X PUT --data-binary @examples/submission/submission.pdf \
  "$URL/knowledge/$KB/submissions/$ACCEPTANCE_SUBMISSION/documents/submission-001" > "$RESULT"
jq -e --arg digest "$DIGEST" \
  '.ontology_sha256 == $digest and .status == "review_required" and (.errors | length == 0)' "$RESULT"
```

The first check compares the candidate revision’s runtime contract with the accepted repository artifact. Keep its digest alongside the image digest. [API contract change process](API_DESIGN.md)

Verify the reader receives 403 for an ungranted KB. Have a separate authorized reviewer inspect the archived Markdown, source spans and staged facts before approving the exact candidate digest. Use the [live acceptance procedure](LIVE_ACCEPTANCE.md) to verify canonical commit and replay, projection freshness, and any tenant integrations enabled for this deployment. Record the revision, digest, outcome and authorized artifact references. Use a dedicated MCP service or job if deploying MCP or the queue worker. The API process exposes the HTTP service.

## 6. Promote or roll back

Use traffic splitting only when both revisions use the **same authoritative writer** and a compatible schema. Moving to HorizonDB requires a single-writer cutover with the prior writers stopped and routed traffic held until the target passes reconciliation. [Database cutover and rollback](HORIZONDB_MIGRATION.md#7-cut-over-or-roll-back)

For the single-revision starting state, route a small percentage to the candidate, check application errors, latency, database writes and projection lag, then complete promotion. Use your recorded routing map for a pre-existing split.

```bash
az containerapp ingress traffic set -g "$RG" -n "$APP" --revision-weight "$OLD=95" "$NEW=5"
# After the acceptance and observation window succeeds:
az containerapp ingress traffic set -g "$RG" -n "$APP" --revision-weight "$NEW=100"
```

Keep the old revision active through the rollback window. To roll back this example, restore the previous routing and verify the authenticated ontology digest and reads on the **application hostname**. Traffic rollback changes the application receiving requests. Database migrations, approved facts and archived artifacts have independent lifecycles. Apply only backward-compatible schema changes during the rollout and use reviewed corrections for accepted data.

```bash
az containerapp ingress traffic set -g "$RG" -n "$APP" --revision-weight "$OLD=100"
az containerapp show -g "$RG" -n "$APP" --query properties.configuration.ingress.traffic -o table
```

## Verification record

On November 22, 2026 the repository gate passed with Python 3.12 and a disposable PostgreSQL 16 database. Pytest reported 235 tests and 11 subtests passed, zero skips and 20 warnings. Lint, compilation and wheel packaging also passed. The ontology test sent a structured-output request through the Foundry client using a mocked HTTP transport, then generated and released the resulting vocabulary and extraction contracts.

The Linux/amd64 image started in live API mode under UID 10001 with a read-only root filesystem, writable scratch space and a mounted test release. The health endpoint responded, protected context required a bearer token, and startup rejected a missing release. The in-image preflight passed against PostgreSQL as a nonowner with the scoped graph policies enabled. These checks used synthetic identity and endpoint settings. Azure model inference, tenant RBAC, private networking and the revision rollout require acceptance in the intended subscription.

### Reuse document conversion across ontology releases

Set the optional revision variable `CONTENT_UNDERSTANDING_ANALYZER_REVISION` to the identifier or SHA-256 of the analyzer configuration actually deployed. Change it when the analyzer changes. The endpoint, service API version, analyzer ID, revision, source bytes, document ID, media type and submission scope identify a reusable parse. A later ontology release or extraction retry can reuse that immutable conversion while generating a new candidate for review. Simultaneous cold requests may each invoke the provider. They converge on one stored parse. Leave the setting unset to preserve existing run IDs and per-run conversion behavior. Enabling or changing it creates new run IDs. Previously issued review URLs still identify their original runs. [Regression coverage](../tests/test_document_parse_reuse.py)

### Roll out the review APIs

1. Give the revision's managed identity the existing scoped archive and canonical-store permissions. The review workflow reuses immutable Blob writes and existing HorizonDB canonical and outbox tables. Mount the reviewed document grant file on **each** REST and MCP replica if enabling source restrictions. [Document access rollout](DOCUMENT_VISIBILITY.md)
2. Upgrade all Service Bus consumers that handle fact events. Verify they accept `ontology-fusion.fact-retracted.v1` as well as existing commits before enabling writers that can approve withdrawals. An older consumer can dead-letter the new event. [Worker implementation](../src/ontology_fusion/worker.py)
3. Publish the updated v1 OpenAPI contract to APIM and test from the public gateway using a scoped reader, ingester, fact approver and steward. Check the candidate image, role responses, cache behavior, archive retention, Service Bus processing and telemetry delivery in this tenant. [Tenant acceptance](LIVE_ACCEPTANCE.md)
4. Run the reviewed synthetic workflow, capture the rule release, decision hash and workflow tip, withdraw the test fact and replay the decision at the original times. Promote traffic only after the controls pass. If rolling back the API, keep compatible consumers for previously emitted withdrawal events. [Step-by-step procedure](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision)
