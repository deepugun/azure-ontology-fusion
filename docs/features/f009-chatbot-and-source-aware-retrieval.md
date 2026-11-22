# F009 — Chatbot and source-aware retrieval

**Status:** Implemented to varying degrees; consult `../CAPABILITIES.md` and live acceptance evidence. This specification does not imply live deployment.

## Business outcome
Answer questions using canonical and separately cited IQ sources.

## Inputs and outputs
- **Input:** User identity, question, valid/known dates, allowed tools.
- **Output:** Answer text, citations, per-source statuses, both as-of dates, answer mode and ontology version and digest.
- **Contract:** All records must carry tenant/source identifiers, ontology release identity where relevant, and explicit processing status. Never infer unsupported external API fields.

## Processing behavior
1. Authorize the knowledge base and submission, then retrieve approved facts at the requested business and recorded times.
2. Match fact predicates to the active extraction profile and build citations from their evidence.
3. Retrieve the requested optional sources. A graph query selects relationship predicates and traversal bounds.
4. When a model and evidence are available, send the profile summary and citations to the model. Validate its response schema and the citation IDs attached to every sentence.
5. Return the answer with its ontology digest and archive the scoped answer record for feedback.

## Governance and security
Per-source authorization; no automatic promotion of retrieved content. Reviewer decisions must be attributable and auditable. Denied access fails closed.

## Failure and recovery
Inspect per-source statuses for missing evidence, partial retrieval and upstream failures. Distinguish retryable transport failures from invalid data or authorization failures. Avoid partial canonical commits.

## Acceptance and verification
Local chat tests; live multi-IQ acceptance pending. Add negative tests for access denial, missing evidence, duplicates, stale versions, and invalid data before claiming enterprise readiness.

## Architectural rationale
Keep this responsibility behind the existing module boundary rather than creating a new service or dependency. Refer to `../DECISIONS.md`, `../ARCHITECTURE.md`, and `../GOVERNANCE.md` for alternatives and ownership.
