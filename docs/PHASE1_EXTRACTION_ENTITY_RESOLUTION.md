# Phase 1: bounded iterative extraction and entity match proposals

## Scope and status
Implemented locally: `recover_missing_fields` and `propose_entity_matches`; six deterministic tests passed. The pipeline accepts `recovery_passes=0..3` (default **zero** to preserve current behavior). Entity proposals are a standalone, review-only component: they are **not yet wired into a persistent cross-source entity-review registry**. No live Foundry or Fabric model was tested.

## Why this design
- The approved ontology continues to define the extraction schema. Recovery does not create fields or alter the ontology.
- A bounded follow-up pass can recover missing observations without replacing accepted observations. Each recovered value requires an exact quote and character offsets, and the source/ontology hashes must match.
- No fuzzy automatic entity merge. Names are ambiguous; a matching namespaced stable identifier yields a stronger **proposal**, not an identity commitment.
- No new runtime dependencies, queue, or service. Both functions can be tested using the existing model protocol.

## End-to-end flow
```mermaid
flowchart TD
 A[Approved ontology profile] --> B[Initial extraction]
 D[Source Markdown] --> B
 B --> C{Missing fields?}
 C -->|yes and opted in| E[Bounded recovery calls]
 D --> E
 A --> E
 E --> F[Exact quote and datatype validation]
 C -->|no| G[Candidate review]
 F --> G
 H[Document entities] --> I[Review-only identity proposals]
 J[Fabric entities] --> I
 I --> K[Steward identity mapping review - future integration]
 G --> L[Existing fact approval and commit]
```

## Contracts
- `recover_missing_fields(model, markdown, original, bundle, max_passes=1, chunk_budget=12000) -> Extraction`.
- `Pipeline(..., recovery_passes=1)` opts into recovery; recovery budget is part of the deterministic run ID.
- `EntityRecord(source_id, entity_type, display_name, stable_identifiers)`; stable identifiers must have a namespace, for example `policy:ABC-42`.
- `propose_entity_matches(left, candidates, max_candidates=1000) -> list[MatchProposal]`; proposals include reason, score, and `requires_review=True`.

## Security and governance
Source text is explicitly untrusted in the model prompt. Recovery fails closed on changed source/ontology, malformed JSON, invalid quotes, or invalid types. Invalid candidates are not accepted. Model-proposed values never bypass existing fact review. Cross-source matches are never auto-committed. An identity mapping review UI and persistence workflow must be designed before enabling these proposals in canonical entity IDs.

## Limitations and risks
Recovery currently repeats the strict extraction schema over bounded chunks; it can increase inference costs and can recover conflicting values from different chunks. A conflicting recovery requires an explicit review path; this implementation does not silently select a winner. This first phase does not perform learned probabilistic entity matching, graph-based blocking, or active-learning calibration. Production requires representative labeled documents, precision/recall evaluation, token budgets, source permission checks, and live Azure acceptance.

## Verification
`PYTHONPATH=src python -m pytest -q tests/test_phase1_recovery_resolution.py`: **6 passed**. Full suite: collection blocked by missing `mcp`. Excluding MCP: **112 passed, 24 failed** due to missing `pyshacl`, `azure`, and `microsoft` packages; **11 subtests passed**. Ruff unavailable. No live service verification. These are environment limitations, not proof of full correctness.

## References
- [Microsoft Content Understanding what's new](https://learn.microsoft.com/azure/ai-services/content-understanding/whats-new)
- [Microsoft Content Understanding grounding](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/document/analyzer-improvement)
- [Microsoft agentic mode preview](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/quickstart/agentic-mode)
