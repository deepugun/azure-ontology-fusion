# Skill 18 — Competitive ontology discovery and schema evolution

**Architecture:** Markdown from Content Understanding → structured Foundry concept proposals → exact-span evidence → cross-document aggregation → existing TTL comparison → review-only TTL additions → steward approval → new release.

**Why:** Fixed extraction profiles cannot discover new vocabulary. This component uses corpus evidence to suggest additions without allowing models to modify authoritative ontology definitions.

**Microsoft-first choice:** existing Foundry structured-output adapter; RDFLib for Turtle; SHACL for validation. FalkorDB is a *research reference*, not a required runtime dependency. No extra graph database is provisioned.

**Code:** `src/ontology_fusion/discovery.py`, `src/ontology_fusion/extraction.py`, `src/ontology_fusion/ontology.py`, `tests/test_discovery.py`.

**Try:** Run `python -m pytest tests/test_discovery.py -q`. Review `docs/COMPETITIVE_ONBOARDING.md` and try the `discover-corpus` command in an authorized Azure development environment.

**Tradeoffs:** Matching only full IRIs avoids false synonym merges but misses equivalent concepts with different names. Multiple-source evidence reduces one-off hallucinations but can miss rare valid concepts. Model output remains untrusted and steward approval is required.

**References:** https://github.com/FalkorDB/GraphRAG-SDK ; https://learn.microsoft.com/en-us/azure/foundry/ ; https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/overview
