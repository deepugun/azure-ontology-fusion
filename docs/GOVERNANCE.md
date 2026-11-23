# Governance, authority, and change-control paths

## Authorities and separation of duties

The table pairs the application boundary with the human owner responsible for the deployment. Assign independent people or identities in the tenant when a second-person decision is required. Role checks permit multiple roles on one principal.

| Asset | Proposer | Approver | Authoritative location | Change gate |
|---|---|---|---|---|
| Ontology classes and properties | Scoped authoring workflow | `Ontology.Steward` and the accountable domain owner | Archived release package and pinned serving bundle | Validate the profile and review the change and candidate digests before publishing |
| Extraction schema and prompt | Extraction engineer/model workflow | Domain steward + engineering reviewer | Pinned release manifest | Source-grounded regression suite |
| Fabric source mappings | Data engineer | Data owner + ontology steward | Versioned mapping file | Schema and identity reconciliation |
| Extracted assertion | Model or structured ingestion | Evidence validator/reviewer | Assertion store | Quote, identity, source, type checks |
| Canonical fact version | Ingestion/correction workflow | `Fact.Approver` with KB access | Canonical PostgreSQL fact history | Candidate and ontology digests, expected revisions, evidence checks |
| Graph projection | Outbox worker | Automated contract checks | Rebuildable RDF/graph index | Idempotent projection and lineage |
| IQ retrieval answer | User-scoped chatbot | Not an approval operation | Ephemeral answer + citations | Permission checks and source labeling |
| Feedback correction | Chatbot user/agent | Authorized human reviewer | Review queue then canonical commit | Stale-version and source review |
| Code or dependency update | Codex/Dot/developer | Code owner + security review | Git repository | CI, threat review, dependency checks |

## Document access

The data owner reviews named Entra subjects for each source and explicitly authorizes principals who may see combined submission results. The platform owner distributes the approved grant file to every API, MCP and worker replica and verifies a revocation with existing credentials. [Operator procedure](DOCUMENT_VISIBILITY.md)

## Change paths

### Ontology change
Discover or import the proposed vocabulary, generate a draft, inspect the extraction schema and shapes, and review the vocabulary changes. Verify the change-review artifact and candidate digest before a steward publishes the release package. The platform owner promotes the approved package into a serving revision after acceptance. Keep the decision rationale with the release evidence. [API workflow](API_WORKFLOW.md)

### Fact correction
Ingestion or correction stages a candidate. The `Fact.Approver` review endpoint checks its digest, rejects blocked candidates, and records the authenticated reviewer. An approval then calls `commit_many`, which writes bitemporal versions and outbox events atomically using expected revisions and a command ID. A rejection records the decision. Read back both time coordinates and inspect the graph generation after rebuilding. [Review and commit implementation](../src/ontology_fusion/pipeline.py)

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

## Review evidence

Record the change request, affected extraction profiles and bindings, semantic and data impact, source evidence, regression results, release manifest and rollback decision. For a release to a tenant, the application owner records the evaluated revision, UTC run time, domain and security reviewers, and the outcome of each required gate. Keep the approval record in the access-controlled release system. [API evaluation](evals/API_EVALUATION.md) · [Human tenant review](evals/RED_TEAM_CASES.md)
