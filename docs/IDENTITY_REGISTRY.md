# Identity-review registry — local reference implementation

## Scope and rationale

`src/ontology_fusion/identity_registry.py` implements persistent, audited proposals for linking document and Fabric source identities. It is deliberately **not** a destructive merge engine. The Phase 1 matcher (`entity_resolution.py`) proposes matches; an application may submit those proposals to the registry. A steward must explicitly approve each link. No automatic promotion to canonical facts occurs.

SQLite is used only for deterministic local testing without a new dependency or cloud service. A PostgreSQL reference registry is available in `postgres_governance.py`. Production integration still needs an Entra-authenticated API, server-side tenant scoping, and audited authorization. This implementation is not wired into the API, chatbot, or existing canonical fact store.

## Workflow

```mermaid
flowchart TD
 A[Document identity] --> C[Phase 1 candidate matcher]
 B[Fabric identity] --> C
 C --> D[Persistent pending proposal]
 D --> E{Authenticated steward review}
 E -->|Approve| F[Approved link, version 2]
 E -->|Reject| G[Rejected proposal]
 F --> H{Correction required?}
 H -->|Revoke| I[Revoked link, version 3]
 D --> J[Immutable decision events]
 F --> J
 G --> J
 I --> J
```

## Contract and examples

```python
from ontology_fusion.identity_registry import IdentityRegistry
registry = IdentityRegistry('.local/identity-review.db')
proposal = registry.propose(tenant='example', entity_type='Organization',
    left_id='document:insured-1', right_id='fabric:account-42',
    reason='matching namespaced identifier', score=1.0, actor='matching-worker')
registry.decide(tenant='example', proposal_id=proposal.proposal_id,
    decision='approved', expected_version=1, actor='steward-1',
    rationale='verified registration number against source evidence')
print(registry.approved_links(tenant='example'))
```

### Governance
- Proposed matches are never automatically approved, even with score 1.0.
- A proposal is unique per tenant, entity type and unordered source-ID pair.
- Approval rejects another approved link sharing either endpoint within the same tenant and entity type. This deliberately favors precision over many-to-one linking.
- Decisions use expected-version checks to reject stale review actions.
- Only pending → approved/rejected and approved → revoked are supported. Revocation does not delete audit history.
- The `actor` field is audit metadata **not authentication**. The caller must enforce Entra identity and an independent steward role; do not expose `decide` directly to an untrusted client.
- A revocation changes the active identity mapping only. Reprocessing downstream facts and graph projections is a separate future requirement.

### Limitations / production acceptance
- SQLite does not provide tenant row-level security, encryption-at-rest guarantees, a remote service contract, or production-scale concurrency. File permissions must be protected.
- No review UI, API routes, outbox, lineage-to-source evidence hash, transitive cluster resolution, or Fabric entity mapping publication is included.
- No independent role check or reviewer/proposer separation is enforced by this reference class.
- A direct approved link is not the same as a verified equivalence cluster. Some valid one-to-many relationships may be rejected by the conservative conflict policy.
- Production migration must add SQL migrations, authorized API, identity provider validation, evidence records, monitoring, rollback/replay, and live concurrency tests.

## Verification
Run `PYTHONPATH=src python -m pytest -q tests/test_identity_registry.py tests/test_phase1_recovery_resolution.py`. Local tests cover persistence, approval, revocation, duplicate detection, conflicts, tenant isolation, stale review and invalid input. This is not a live Azure test.
