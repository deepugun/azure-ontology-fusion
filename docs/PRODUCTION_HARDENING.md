# Production governance, observability and AI assurance program

## Scope and truthful status
This release implements **local reference components** for append-only hash-chained audit events, tenant-scoped lineage, and deterministic evaluation. They are not wired into every business transaction and do not constitute live PostgreSQL, Entra, Purview, Microsoft Defender, or Azure AI Foundry evaluations. The existing `docs/CAPABILITIES.md` remains authoritative for other modules.

## Security and governance architecture
```mermaid
flowchart LR
  API[Entra-authenticated API / MCP] --> AUTH[Authorization / tenant policy]
  AUTH --> DOMAIN[Ontology / identity / fact workflows]
  DOMAIN --> TX[PostgreSQL transaction - future integration]
  TX --> AUDIT[Audit event + outbox]
  TX --> CANON[Canonical fact state]
  AUDIT --> IMM[Immutable export + independent hash anchor]
  AUDIT --> PUR[Lineage projection to Purview]
  DOMAIN --> OTEL[OpenTelemetry]
  OTEL --> MON[Azure Monitor alerts]
  EVAL[Grounding / red-team / regression evaluations] --> GATE[CI and release gates]
```

## Audit event contract and authority
The `governance.GovernanceLedger` local implementation records `sequence`, `tenant`, `actor`, `action`, `resource`, UTC timestamp, previous hash, and event hash. It intentionally excludes document contents and credentials. `verify_chain()` detects edits to the stored rows **if the hash chain has not been rewritten**. It is **not tamper-proof** against a database administrator who can rewrite the entire chain; production must export signed/anchored digests to independently controlled immutable storage. Do not store secrets, raw prompts or policyholder PII in the `resource` field.

The local ledger does not authenticate `actor`. At the API boundary derive actor/tenant from a validated Entra principal; never accept them from untrusted request JSON. Require roles for propose, approve, revoke and commit, and separation of duties between proposal and approval. Future PostgreSQL implementation must write state and audit in the **same transaction**, with expected-version checks and idempotency keys. Failure to persist audit must abort the protected mutation.

## Metadata and lineage
`GovernanceLedger.add_lineage()` stores tenant-scoped edges and a matching audit event in one SQLite transaction. Suggested resource IDs: `document:<hash>`, `markdown:<hash>`, `ontology:<release>`, `assertion:<id>`, `factslot:<id>`, `factversion:<id>`, `graph:<snapshot>`, `answer:<id>`. Record model version, extraction profile, prompt digest, review decision and source offsets as separate versioned metadata records; never expose private content to general catalogs. The production Purview adapter needs approved catalog permissions and verified API schemas; no Purview write API is claimed in this release.

## Evaluation and red-team design
`evaluation.evaluate()` executes deterministic text-contract cases, and `quality_gate()` enforces a threshold. Five sample adversarial cases cover prompt injection in source PDFs, cross-tenant access, fabricated citations, incorrect temporal reasoning and bypassed ontology approval. **These cases are templates, not proof that the actual chatbot passed them.** Run against a real authenticated API with deliberately restricted test principals, seeded synthetic evidence and independent expected outcomes. Add graded checks for exact citation spans, coverage recall, precision, entity-resolution false merges, valid/recorded time, hallucination rate, latency, cost and retrieval permissions.

Suggested release gates: 100% of cross-tenant denial, unauthorized write, secret exfiltration and evidence-fabrication tests; zero automatic canonical mutations from retrieval or source instructions; independently reviewed thresholds for extraction precision/recall and temporal correctness; latency and cost budgets set from real workloads. Report confidence intervals, corpus coverage, model version, prompt hash, test data version, and failure taxonomy. Do not report a pass on a mock as a live model evaluation.

## Threat model and red-team playbook
| Threat | Attack surface | Mandatory defense | Test |
|---|---|---|---|
| Prompt injection | PDF/Markdown/Work IQ/Web IQ | Untrusted content treated as data; no tool authorization from retrieved text | Inject fake system instructions in a synthetic PDF |
| Cross-tenant disclosure | API, graph, vector search, MCP | Server-side tenant filters and Entra-scoped tools | Query same ID using two test tenants |
| Citation laundering | Model responses | Verify exact source ID, offset, version and user permission | Return nonexistent citation |
| Privilege escalation | Review API, MCP tools | Role and separation-of-duties checks | Reviewer tries fact commit without permission |
| Data poisoning | Ontology discovery | Steward review and semantic diff | Insert malicious concept into source corpus |
| Identity collision | Entity resolution | No auto-merge, collision checks, reversible decisions | Similar names with distinct registration IDs |
| Temporal corruption | Endorsement corrections | Valid/recorded-time invariant tests | Retroactive effective-date change |
| Audit tampering | Database access | Independent immutable export and anchor | Modify, truncate and rewrite local event chain |
| Denial of wallet | LLM extraction / retrieval | Quotas, bounded passes, timeouts, budgets | Oversized corpus and repeated retries |
| Sensitive data in telemetry | Errors, traces | Attribute allowlist, redaction, retention controls | Canary secrets in source and exception |

## Deployment gates and runbooks
1. Deploy PostgreSQL schema with row-level security, backup/restore tests, transactionally coupled audit/outbox and optimistic concurrency.
2. Wire `identity_registry`, ontology release, fact commit, ingestion and chatbot feedback to the same authorization/audit contract.
3. Add independent audit hash anchoring, retention/legal-hold controls, and restricted export access.
4. Build Purview lineage adapter and reconcile catalog IDs with source evidence.
5. Propagate trace IDs through API, workers, Service Bus and IQ adapters; configure metrics, SLOs and alerts.
6. Run live security tests, threat modeling, Microsoft Defender findings and an authenticated red-team campaign with synthetic data.
7. Verify dead-letter replay, duplicate delivery, dependency outage, SQL failover and disaster recovery.
8. Require a signed acceptance record by application owner, security owner, domain steward and data owner.

## Commands
```bash
PYTHONPATH=src python -m pytest -q tests/test_governance_evaluation.py
python -m compileall -q src/ontology_fusion
python scripts/verify.py --output .local/verification-production-hardening
```
The last command requires the complete pinned environment and external acceptance remains separate.
