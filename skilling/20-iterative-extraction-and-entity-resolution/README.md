# Skilling: iterative extraction and identity reconciliation

Start with `src/ontology_fusion/extraction.py`, then `pipeline.py`, `entity_resolution.py`, and `tests/test_phase1_recovery_resolution.py`.

**Exercise 1:** Introduce a missing required field, enable `recovery_passes=1`, and confirm an exact quote is needed to recover it. **Exercise 2:** Change the Markdown hash and verify recovery refuses to run. **Exercise 3:** Compare identical organization names with different stable identifiers; verify a reviewer is still required. **Exercise 4:** Design a steward-owned identity-mapping registry with audit trail, tenant scope, and merge reversal.

**Tradeoff:** Multiple LLM calls improve recall but increase latency and cost. Automatic fuzzy merges improve throughput but create potentially irreversible identity corruption. The initial implementation prioritizes traceability and conservative matching. See `docs/PHASE1_EXTRACTION_ENTITY_RESOLUTION.md` and Microsoft Content Understanding grounding documentation.
