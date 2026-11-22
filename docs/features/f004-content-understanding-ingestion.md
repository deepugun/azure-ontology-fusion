# F004 — Content Understanding ingestion

**Status:** Implemented to varying degrees; consult `../CAPABILITIES.md` and live acceptance evidence. This specification does not imply live deployment.

## Business outcome
Parse one PDF and preserve source content.

## Inputs and outputs
- **Input:** PDF, analyzer config, tenant-scoped request.
- **Output:** Markdown, analyzer JSON, source references.
- **Contract:** All records must carry tenant/source identifiers, ontology release identity where relevant, and explicit processing status. Never infer unsupported external API fields.

## Processing behavior
1. Validate authorization, request shape, scope and resource limits.
2. Read only approved source material and pinned schema versions.
3. Produce traceable intermediate artifacts and record the relevant correlation identifier.
4. Apply domain validation and route ambiguity to review rather than silently accepting it.
5. Commit or publish only through the designated authority; preserve replayability.

## Governance and security
Managed identity, content minimization, immutable source hashes. Reviewer decisions must be attributable and auditable. Denied access fails closed.

## Failure and recovery
Timeout, polling, malformed results, unsupported PDF. Distinguish retryable transport failures from invalid data or authorization failures. Avoid partial canonical commits.

## Acceptance and verification
Mocked adapter tests; live service acceptance pending. Add negative tests for access denial, missing evidence, duplicates, stale versions, and invalid data before claiming enterprise readiness.

## Architectural rationale
Keep this responsibility behind the existing module boundary rather than creating a new service or dependency. Refer to `../DECISIONS.md`, `../ARCHITECTURE.md`, and `../GOVERNANCE.md` for alternatives and ownership.
