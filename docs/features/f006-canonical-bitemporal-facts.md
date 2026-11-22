# F006 — Canonical bitemporal facts

**Status:** Implemented to varying degrees; consult `../CAPABILITIES.md` and live acceptance evidence. This specification does not imply live deployment.

## Business outcome
Record approved facts by valid and recorded time.

## Inputs and outputs
- **Input:** Authorized decisions, source evidence, normalized FactSlot.
- **Output:** Versioned facts and outbox.
- **Contract:** All records must carry tenant/source identifiers, ontology release identity where relevant, and explicit processing status. Never infer unsupported external API fields.

## Processing behavior
1. Validate authorization, request shape, scope and resource limits.
2. Read only approved source material and pinned schema versions.
3. Produce traceable intermediate artifacts and record the relevant correlation identifier.
4. Apply domain validation and route ambiguity to review rather than silently accepting it.
5. Commit or publish only through the designated authority; preserve replayability.

## Governance and security
Fact commit permission independent of review; preserve old versions. Reviewer decisions must be attributable and auditable. Denied access fails closed.

## Failure and recovery
Overlapping intervals, duplicate commit, concurrent corrections. Distinguish retryable transport failures from invalid data or authorization failures. Avoid partial canonical commits.

## Acceptance and verification
The temporal and PostgreSQL integration suites cover fact history and transactional writes. Concurrency and recovery under the target Azure Database for PostgreSQL workload require tenant acceptance.

## Architectural rationale
Keep this responsibility behind the existing module boundary rather than creating a new service or dependency. Refer to `../DECISIONS.md`, `../ARCHITECTURE.md`, and `../GOVERNANCE.md` for alternatives and ownership.
