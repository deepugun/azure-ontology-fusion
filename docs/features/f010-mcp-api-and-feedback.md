# F010 — MCP API and feedback

**Status:** Implemented to varying degrees; consult `../CAPABILITIES.md` and live acceptance evidence. This specification does not imply live deployment.

## Business outcome
Expose approved tools and accept reviewable corrections.

## Inputs and outputs
- **Input:** Authenticated request, tool args, feedback.
- **Output:** Read-only results, review items, authorized corrections.
- **Contract:** All records must carry tenant/source identifiers, ontology release identity where relevant, and explicit processing status. Never infer unsupported external API fields.

## Processing behavior
- `get_ontology` returns the serving release version, digest, field definitions and relationships after a `Knowledge.Read` check.
- `query_facts` returns the release summary and approved facts scoped to a submission and both requested dates.
- `ask_knowledge` calls the same chat service as HTTP. `submit_feedback` records a review item linked to the answer.
- `graph_snapshot` and `graph_neighbors` are available in the authenticated PostgreSQL runtime. Both check caller scope and projection freshness.

## Governance and security
Read tools cannot commit; separate roles and tenant scoping. Reviewer decisions must be attributable and auditable. Denied access fails closed.

## Failure and recovery
Malformed claims, replay, stale review, unauthorized writes. Distinguish retryable transport failures from invalid data or authorization failures. Avoid partial canonical commits.

## Acceptance and verification
Local MCP and JWT tests; external host validation pending. Add negative tests for access denial, missing evidence, duplicates, stale versions, and invalid data before claiming enterprise readiness.

## Architectural rationale
Keep this responsibility behind the existing module boundary rather than creating a new service or dependency. Refer to `../DECISIONS.md`, `../ARCHITECTURE.md`, and `../GOVERNANCE.md` for alternatives and ownership.
