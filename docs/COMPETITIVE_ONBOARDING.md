# Competitive onboarding: ontology induction and governed evolution

## Scope of this change

**Implemented:** `ontology_fusion.discovery.discover_ontology_from_corpus` aggregates source-grounded candidate OWL classes and properties across Markdown documents, merges evidence only when the IRI and signature match, checks candidates against a released ontology, separates additions from matches and conflicts, and emits an explicit review-only extension TTL. No accepted ontology or canonical facts are modified. `ontology-fusion --live discover-corpus` invokes the existing Foundry structured-output adapter; offline tests inject a deterministic model and reuse the **one** synthetic submission.

**Not implemented:** FalkorDB runtime, automatic graph ingestion from discovered vocabulary, automatic ontology PR creation, a steward GUI, probabilistic synonym alignment, multi-corpus quality benchmark, or a live Azure/Fabric validation. Those remain separate acceptance gates.

## Why this design

FalkorDB GraphRAG SDK documents both corpus-based `Ontology.from_sources` and additive `suggest_schema_extensions`. We adopt the **pattern**, not its implementation or infrastructure. The enterprise ontology is Git-governed; Microsoft Foundry is the only configured runtime model; Fabric TTL is reconciled separately using the existing `reconcile` command. This avoids a second graph database and ensures candidate suggestions cannot silently become production definitions.

Reference: https://github.com/FalkorDB/GraphRAG-SDK and https://docs.falkordb.com/graphrag

## Data flow

1. Content Understanding emits Markdown with source identifiers (existing parser path).
2. `discover-corpus` reads bounded `.md` files from an explicitly selected directory.
3. Each chunk goes to a strict JSON model schema; every candidate must cite an exact quote and codepoint span.
4. Identical candidate signatures across sources consolidate their evidence; incompatible signatures become conflicts.
5. Approved TTL is read-only; existing matching IRIs are reported as matches, and incompatible definitions are conflicts.
6. New supported candidates are serialized to `extensions.ttl`; `discovery.json` contains coverage and evidence for review.
7. **Human steward approval and ontology release** use the existing separate release workflow. The discovery output itself is never an approved release.
8. Fabric ontology export is reconciled with corpus extensions in the existing `reconcile` command. Ambiguous business equivalence remains a human decision.

## Example invocation (requires existing Foundry deployment and Entra identity)

```bash
ontology-fusion --live discover-corpus \
  --corpus examples/submission \
  --namespace https://example.org/insurance/ \
  --approved-ttl ontology/baseline/ontology.ttl \
  --min-sources 1 \
  --output .local/discovery
```

Do not treat one synthetic submission as evidence of corpus-wide accuracy. For production use, set `--min-sources` based on measured quality and test on a labeled multi-document corpus. Review `discovery.json` before any proposed TTL merge.

## Future benchmark adapters

- **FalkorDB GraphRAG SDK:** compare ontology induction precision/recall and extension detection; optional isolated benchmark only.
- **KnowledgeGraphBuilder:** compare OWL-to-extraction prompt compilation and SHACL conformance.
- **LangExtract:** compare evidence span accuracy and multiple-pass coverage.
- **Microsoft GraphRAG:** compare corpus-level concept coverage and community summaries, not canonical fact acceptance.
- **Graphiti:** test temporal contradiction and retraction scenarios against the canonical bitemporal store.
- **Azure GPT-RAG / Foundry IQ:** evaluate source-aware retrieval and agent orchestration; maintain permission boundaries for Fabric, Work IQ and Web IQ.

## Quality gates before onboarding a competitor implementation

- Confirm dependency license and data-handling model.
- Verify tenant and knowledge-base isolation.
- Reject invented quotes and conflicting ontology definitions.
- Prove existing ontology releases and fact history are unchanged.
- Preserve source-level provenance and source hashes.
- Compare semantic accuracy against a labeled corpus (not just JSON validity).
- Run the single-submission smoke suite, then separate multi-document acceptance tests.
- Require steward-reviewed PRs for new classes and relationships.

## Resource limits and operational safety

`DiscoveryConfig` now requires positive document count, total character, per-document character, and per-document candidate budgets. Inputs over these budgets fail before aggregation (and document-size checks occur before model calls). Defaults: 100 documents, 1,000,000 total characters, 100,000 characters per document, and 500 distinct candidates per document. These are application safeguards, not a substitute for Foundry request timeouts, model output-token limits, tenant quotas, or authorization. See `docs/ENGINEERING_REVIEW.md` for verification status and remaining risks.
