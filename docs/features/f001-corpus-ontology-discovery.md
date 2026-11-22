# F001 — Corpus ontology discovery

**Status:** Implemented to varying degrees; consult `../CAPABILITIES.md` and live acceptance evidence. This specification does not imply live deployment.

## Business outcome
Discover proposed business classes and properties from parsed Markdown.

## Inputs and outputs
- **Input:** Source document and source offsets; current ontology release.
- **Output:** Evidence-backed proposals and conflicts.
- **Contract:** All records must carry tenant/source identifiers, ontology release identity where relevant, and explicit processing status. Never infer unsupported external API fields.

## Processing behavior
1. Validate authorization, request shape, scope and resource limits.
2. Read only approved source material and pinned schema versions.
3. Produce traceable intermediate artifacts and record the relevant correlation identifier.
4. Apply domain validation and route ambiguity to review rather than silently accepting it.
5. Commit or publish only through the designated authority; preserve replayability.

## Governance and security
No unreviewed proposal may change the approved ontology. Reviewer decisions must be attributable and auditable. Denied access fails closed.

## Failure and recovery
Bounded document and proposal counts; duplicate evidence; invalid spans. Distinguish retryable transport failures from invalid data or authorization failures. Avoid partial canonical commits.

## Acceptance and verification
Local unit and contract tests; live multi-document evaluation pending. Add negative tests for access denial, missing evidence, duplicates, stale versions, and invalid data before claiming enterprise readiness.

## Architectural rationale
Keep this responsibility behind the existing module boundary rather than creating a new service or dependency. Refer to `../DECISIONS.md`, `../ARCHITECTURE.md`, and `../GOVERNANCE.md` for alternatives and ownership.
