# Production governance and assurance

Use this guide to decide which evidence a deployment still needs. Start with the normal [API workflow](API_WORKFLOW.md), run the [evaluation](evals/API_EVALUATION.md), then complete [live acceptance](LIVE_ACCEPTANCE.md) on the candidate revision.

## Follow one decision through storage

1. The gateway validates the Entra token. The API or MCP host verifies the caller and checks application roles, KB grants and the serving release scope. Review the gateway configuration, backend reachability and the assigned test identities in the tenant.
2. Ingestion archives source bytes and derived observations. A fact reviewer approves the exact candidate digest. The canonical store checks revisions and writes the fact versions and outbox events in one database transaction. Archive writes have their own retry and recovery boundaries. Inspect the stored candidate, decision, commit and outbox record for the same run. [Pipeline](../src/ontology_fusion/pipeline.py) · [Canonical store](../src/ontology_fusion/temporal.py)
3. A scoped projection rebuild creates a derived generation. Compare its source revision and fresh snapshot with the approved facts at both timestamps. Re-delivery should preserve the logical result and an obsolete generation should report its freshness failure. [Projection operations](graph/OPERATIONS.md)
4. A chat answer carries citations and source availability. Follow a citation to permitted evidence, then follow feedback to its review item. Verify the canonical versions before and after feedback. [Governance responsibilities](GOVERNANCE.md)

## Audit and lineage boundaries

The reference governance ledgers record tenant, actor, operation, resource reference and hash-chain state. They provide tenant-scoped lineage queries. The SQLite and PostgreSQL implementations require callers to supply actor and tenant. Application workflows also have their own authorization checks and review records. A complete, transactionally integrated audit trail across all mutations remains a production integration task. [SQLite ledger](../src/ontology_fusion/governance.py) · [PostgreSQL ledger](../src/ontology_fusion/postgres_governance.py)

For workloads that require external audit assurance, assign a separate owner for immutable exports and digest anchoring. Verify a controlled export and restore. Record the retention period, readers, key ownership and evidence location. A party that can rewrite the entire database can recompute an unanchored hash chain. A Purview lineage feed needs a configured exporter, catalog permissions and an independently verified export record.

## Observe the candidate

| Signal | Owner | Evidence to capture |
| --- | --- | --- |
| Gateway and backend reachability | Platform operator | Allowed gateway route, denied public backend access, expected HTTP or MCP response, and the serving revision. |
| Stage failures and duration | Application operator | Exercise successful and failed staging, review, chat and projection operations with test data. Match stage names, time windows and error classes to telemetry. Check export delivery and diagnostic retention. |
| Reviewed facts and graph freshness | Data owner | Compare scoped version IDs, active generation, both timestamps and outbox progress. Confirm that a delayed projection reports its state. |
| Queue and recovery | Messaging operator | Evidence of dispatch, completion, duplicate handling and operator-owned recovery for a controlled failure in the existing queue. |
| Quality and model behavior | Domain steward | Per-case results for reviewed expected values and citations. Record model deployment and prompt or profile revision. |
| Scope, privacy and costs | Security and service owners | Test principal grants, allowed sources, retention configuration, quota and cost monitoring, and a reviewed telemetry sample. |

`telemetry.py` instruments named stages and error classes. Azure Monitor export depends on host configuration and the installed exporter. Set the team's latency, volume, retry, spend and backlog thresholds from its workload. Record an observed alert and its owner before treating it as an operational control. [Telemetry implementation](../src/ontology_fusion/telemetry.py)

## Release evidence

The November 22, 2026 local follow-along rehearsal exercised the sample with PostgreSQL 16.16. Tenant role assignments, private networking, restore, diagnostic export, privileged operations and live model behavior require evidence from the target environment. Keep the owner's decision and dates alongside the candidate release record. [Local results](../verification/FOLLOW_ALONG_RESULTS.md) · [Human tenant review](evals/RED_TEAM_CASES.md)

```bash
python -m pytest -q tests/test_governance_evaluation.py
python scripts/evaluate_api.py --output .local/evals/report.json
python scripts/verify.py --output .local/verification-production-hardening
```

The REST process emits `api_request` records with the registered operation name, HTTP status and elapsed milliseconds to the `ontology_fusion` logger. These records omit request bodies, URL parameters, tokens, source quotes and reviewer rationales. When Azure Monitor export is configured, verify delivery in Application Insights and the connected workspace. Use the restricted Blob decision and workflow receipts and the HorizonDB retraction command for the corresponding business audit. Apply the tenant’s retention, diagnostic settings and access policies to those stores. [Review operations](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision)
