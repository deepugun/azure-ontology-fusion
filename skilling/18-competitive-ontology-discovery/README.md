# Skill 18 — Competitive ontology discovery and schema evolution

**Architecture:** Markdown from Content Understanding → structured Foundry concept proposals → exact-span evidence → cross-document aggregation → existing TTL comparison → review-only TTL additions → steward approval → new release.

**Why:** Fixed extraction profiles cannot discover new vocabulary. This component uses corpus evidence to suggest additions without allowing models to modify authoritative ontology definitions.

**Microsoft-first choice:** existing Foundry structured-output adapter; RDFLib for Turtle; SHACL for validation. FalkorDB is a *research reference*, not a required runtime dependency. No extra graph database is provisioned.

**Code:** `src/ontology_fusion/discovery.py`, `src/ontology_fusion/extraction.py`, `src/ontology_fusion/ontology.py`, `tests/test_discovery.py`.

## Exercise

Use the [discovery onboarding guide](../../docs/COMPETITIVE_ONBOARDING.md) with an authorized steward. Choose Markdown discovery on a configured model or CSV discovery for a local exercise. Inspect the full term IRIs and the evidence attached to each proposed class or property. Pass the complete discovery response to the generation API, inspect the conflict list, and compare the candidate's extraction schema with the serving profile.

Run `python -m pytest -q tests/test_ontology_authoring_api.py` to check HTTP authorization, evidence handling and the generated draft. Study [API evaluation](../../docs/evals/API_EVALUATION.md) to distinguish a successful request from a correct, supported proposal.

**Tradeoffs:** Matching only full IRIs avoids false synonym merges but misses equivalent concepts with different names. Multiple-source evidence reduces one-off hallucinations but can miss rare valid concepts. Model output remains untrusted and steward approval is required.

**References:** https://github.com/FalkorDB/GraphRAG-SDK ; https://learn.microsoft.com/en-us/azure/foundry/ ; https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/overview
