# Governance, authority, and change-control paths

## Authorities and separation of duties
| Asset | Proposer | Approver | Authoritative location | Change gate |
|---|---|---|---|---|
| Ontology classes and properties | Corpus/Fabric discovery agent | Domain steward + ontology owner | Git-reviewed versioned TTL | Semantic diff, SHACL, competency tests, PR |
| Extraction schema and prompt | Extraction engineer/model workflow | Domain steward + engineering reviewer | Pinned release manifest | Source-grounded regression suite |
| Fabric source mappings | Data engineer | Data owner + ontology steward | Versioned mapping file | Schema and identity reconciliation |
| Extracted assertion | Model or structured ingestion | Evidence validator/reviewer | Assertion store | Quote, identity, source, type checks |
| Canonical fact version | Authorized reviewer/service | Independent fact-commit authority | Canonical bitemporal SQL | Expected-version and evidence checks |
| Graph projection | Outbox worker | Automated contract checks | Rebuildable RDF/graph index | Idempotent projection and lineage |
| IQ retrieval answer | User-scoped chatbot | Not an approval operation | Ephemeral answer + citations | Permission checks and source labeling |
| Feedback correction | Chatbot user/agent | Authorized human reviewer | Review queue then canonical commit | Stale-version and source review |
| Code or dependency update | Codex/Dot/developer | Code owner + security review | Git repository | CI, threat review, dependency checks |

## Change paths

### Ontology change
Source discovery → candidate registry → concept alignment → semantic diff → steward review → PR → SHACL/competency/regression tests → versioned release → extraction/mapping compatibility checks → rollout. Rejection is recorded with rationale.

### Fact correction
Document/Fabric observation → evidence-backed assertion → review → independent `fact:commit` authorization → append new bitemporal version → outbox → graph rebuild → query. A review approval is not itself a canonical commit.

### Fabric mapping change
Schema/ontology drift alert → mapping proposal → owner review → backfill impact analysis → staging validation → approved mapping release → controlled Delta MERGE → reconciliation report.

### Chatbot feedback
User flags response → capture source IDs, ontology version, valid/known dates and non-sensitive reason → triage → fact/ontology/prompt/code change route → independent approval → evaluation → deployment. Never train automatically on raw feedback.

### Model, SDK, and Microsoft preview changes
Monitor authoritative release notes → verify supported API and tenant availability → propose ADR and test fixture → run compatibility, permission and regression tests → security approval → opt-in rollout → rollback plan. Preview availability is not production acceptance.

## Mandatory controls
- Entra identity and least privilege; service credentials never embedded in prompts or logs.
- Tenant isolation and permission trimming at every retrieval boundary.
- Human authorization for ontology releases and canonical corrections.
- Evidence hashes, immutable source lineage, reviewer identity, release IDs, and audit events.
- Retention and deletion policies defined by data owners; no blanket assumption that source documents may be retained indefinitely.
- Idempotency keys, expected-version checks, and transaction/outbox consistency.
- Reversible deployment, projection rebuild procedure, incident escalation, and access review.
- CI is a gate, not proof of live service operation.

## RACI
- **Domain steward:** accountable for business meaning and ontology approval.
- **Data owner:** accountable for Fabric source semantics, privacy and retention.
- **Application owner:** accountable for correctness, reliability and release operations.
- **Security owner:** accountable for identities, permission scopes and threat review.
- **Reviewer:** responsible for evidence-based correction decisions.
- **Agent/Codex/Dot:** may propose and test; cannot self-approve production changes.

## Required review artifacts
Change request; semantic/physical diff; source evidence; security impact; affected extraction profiles and bindings; regression results; rollback steps; signed decision and release manifest.
