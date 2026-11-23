# API operations and recovery

Start with the HTTPS REST gateway ending in `/ontology-fusion/v1`. Use a protected bearer-header file for each authorized role. Read `GET /healthz` to check availability and authenticated `GET /ontology/{kb}` to confirm the serving release. Follow the [API workflow](API_WORKFLOW.md) for request bodies and credentials and [gateway deployment](APIM_DEPLOYMENT.md) for routing to the existing application.

## Follow an ingestion

1. Use `PUT /knowledge/{kb}/submissions/{id}/documents/{document_id}` to stage the source. Record its run ID, candidate digest and errors. The pipeline stores the raw bytes, parses Markdown, extracts under the active profile and validates the candidate.
2. Use `GET …/reviews/{run_id}` to inspect the evidence. The approver posts the exact candidate digest, decision and rationale to the same route. On approval, check the commit receipt and version IDs. The fact batch and outbox events share one transaction.
3. Use `GET …/facts` with `valid_at` and `known_at` to reproduce the approved view. Use the scoped graph rebuild and read operations to check the derived generation. [Graph operations](graph/OPERATIONS.md)

A Fabric structured candidate uses the same entity and predicate mapping. Compare corroborating evidence with the source row and retain the document provenance when evaluating a conflict.

## Application components to inspect

| Component | Code |
| --- | --- |
| Shared types and scoping | `contracts.py`, `auth.py` |
| Ontology/profile compilation and review | `ontology.py`, `change_review.py`, `ontology/baseline/` |
| Grounded extraction | `extraction.py`, `integrations/foundry.py` |
| Ingestion/review/correction | `pipeline.py` |
| Artifacts | `archive.py`, `integrations/storage.py` |
| Canonical history | `temporal.py`, `sql/002_postgresql_canonical_facts.sql` |
| RDF, persistent graph and outbox | `graph.py`, `postgres_graph.py`, `worker.py` |
| Fabric source reads | `integrations/fabric_sql.py` |
| IQ sources | `integrations/iq.py`, `integrations/foundry_iq.py`, `integrations/web_iq.py` |
| Chat/UI/MCP | `chat.py`, `api.py`, `mcp_server.py`, `web/index.html` |
| HTTP authoring and operations | `ontology_authoring_api.py`, `ontology_release_api.py`, `operational_api.py` |
| Composition | `runtime.py` |
| Fabric tables | `notebooks/promote_to_delta.py` |

Python paths are under `src/ontology_fusion/` unless another root is shown.

## Correct a fact

Use `POST /feedback` to record an issue against an answer. Stage a replacement through `POST /knowledge/{kb}/submissions/{id}/corrections`, with the original committed run, supported field, new value, exact source quote and business-effective time. Changes to identity, currency or the policy interval require fresh ingestion or reviewed mapping work.

Approve the correction's candidate digest separately. Read the facts as of knowledge times on each side of the recorded correction. If the expected slot revision is stale, inspect the latest history before staging another decision.

## Release an ontology

Generate a draft, validate its profile, review the change against the currently serving base and verify the saved review. The authenticated steward approves both candidate and change-review digests. The release response supplies the archive key and five files. Package those files with a new serving revision, then check its authenticated ontology digest before changing traffic. [Ontology API workflow](API_WORKFLOW.md) · [Rollout](AZURE_DEPLOYMENT.md)

## Recovery table

| Failure | Inspect first | Correct recovery |
| --- | --- | --- |
| Analyzer operation timeout | Provider operation status, preserved run artifacts and polling budget | Check provider status before retrying the same document. A run with archived parsed output can resume from that stage |
| Model schema or evidence failure | Preserved Markdown, extracted fields, candidate errors and contract digest | Correct the source or reviewed contract and compare a fresh candidate. Reusing the same run ID reads the archived candidate |
| Review digest mismatch | Candidate and ontology digest | Review the current candidate; do not reuse old approval |
| SQL concurrency conflict | Current slot revision and competing commit | Rebase the proposed correction on current history |
| Duplicate delivery | Command/event identity | Return/reuse the existing logical result |
| Blob key collision | Existing and proposed content hashes | Preserve both identities; do not overwrite different bytes |
| Projection failure | Outbox event, canonical history | Replay/rebuild projection without extracting again |
| IQ authentication failure | Audience, delegated scope, tenant policy | Report unavailable; fix correct identity path |
| Empty external results | Provider terminal status/result count | Report no results; do not fabricate evidence |
| Fabric graph disagreement | Projection ID, valid/known time, refresh | Query the correct versioned view and refresh deliberately |

## Existing cloud environment

Apply the application schema on the intended Azure HorizonDB primary using the [migration runbook](HORIZONDB_MIGRATION.md), configure the analyzer and provide runtime settings through the deployment environment. Use the [API evaluation runbook](evals/API_EVALUATION.md) to collect case results and the [live acceptance guide](LIVE_ACCEPTANCE.md) to exercise the actual tenant integrations. Set `FUSION_CREDENTIAL_MODE=developer` for the explicit Azure CLI credential path after signing into the configured tenant. Hosted mode uses managed identity; a workstation does not automatically have one. Live CLI user authorization additionally requires an API-audience token and granted application roles.

For Fabric, distinguish raw artifact publication, Delta table promotion, ontology import/binding, and native graph materialization. The notebook loads application tables but does not create a Fabric ontology or Graph item. Historical graph tables must be filtered by projection and both time dimensions; raw historical unions are not current truth.

## Monitoring and maintenance

Track ingestion failures, blocked candidates, review age, stale-write conflicts, outbox age, projection failures, provider latency, and unavailable chat sources. Inspect content-free correlation metadata before enabling more intrusive diagnostics. Confirm retention and restore behavior for the actual stores.

Future automated research should produce tested PRs. Follow [DOT_MAINTENANCE.md](DOT_MAINTENANCE.md); no recurring job is currently enabled by this codebase.

## Trace a submission across Azure services

1. Configure `APPLICATIONINSIGHTS_CONNECTION_STRING` on the API revision, MCP revision and each dispatch/projection worker process. Each process initializes the exporter once. Set the `ontology_fusion` logger to INFO if an existing logging policy raises its threshold. Use a new process to change the destination.
2. Submit an approved synthetic operation through the gateway. Record the UTC window and serving revision. Use a scoped MCP read, dispatch a committed event and let its authorized worker process it. A successful empty poll finishes normally, so inspect the worker settlement counts and the active projection before declaring delivery successful.
3. In the workspace associated with Application Insights, use the query below to locate stages. The API also emits `api_request` with a registered operation name, HTTP status and elapsed milliseconds. MCP emits `mcp.<registered_tool>`. A projection attempt appears as `worker.project` within `worker.poll`. Stage failures include the exception class. Check deployment sampling, export delay and logger level when a record is missing.

   ```kusto
   AppTraces
   | where TimeGenerated > ago(30m)
   | where Message in ("stage_completed", "stage_failed", "api_request")
   | extend stage = tostring(Properties["stage"]), endpoint = tostring(Properties["operation"])
   | project TimeGenerated, OperationId, Message, stage, endpoint,
             status = Properties["status_code"], error = Properties["error_class"]
   | order by TimeGenerated desc
   ```

4. Inspect records for the synthetic request. The application’s stage instrumentation uses fixed operation names and error classes. Check gateway, SDK auto-instrumentation and Container Apps console routing separately for their own attributes and retention. Confirm the app trace excludes prompt text, document passages, bearer tokens and query payloads.
5. Look up the scoped run, review, commit and answer records in Blob/ADLS and reconcile approved versions and transactional outbox rows in PostgreSQL. The answer receipt carries identifiers and hashes. The separate governance ledger records operations explicitly written to it. Purview lineage export and independent immutable anchoring require tenant integration. Preserve the observed timestamps, revision and receipt references in the acceptance record. [Tenant acceptance](LIVE_ACCEPTANCE.md) · [Database resource logs](HORIZONDB_MIGRATION.md#verify-ongoing-recovery-and-operations)
