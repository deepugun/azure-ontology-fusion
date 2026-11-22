# Architecture decision matrix

| Choice | Why selected | Alternative and tradeoff | Revisit when |
|---|---|---|---|
| Git-reviewed Turtle as semantic authority | Portable, auditable ontology releases | Fabric-only ontology simplifies operations but limits portability and round-trip fidelity | Fabric supports full required semantic contracts |
| Dual-source discovery | Captures document semantics and curated structured relationships | Document-only misses transactional keys; Fabric-only misses contractual clauses | One source demonstrably covers both |
| Review before ontology publish | Avoids duplicate/incorrect business definitions | Autonomous updates are faster but high risk | High-quality evidence and governance permit scoped automation |
| Content Understanding + Markdown | Structured extraction plus readable, traceable model input | Raw PDF-only model prompts lose reusable layout provenance | Native multimodal pipeline proves superior with citations |
| JSON Schema + SHACL | Separate model-output constraints from graph semantic validation | OWL-only does not provide closed-world validation | Unified validated schema tooling matures |
| Canonical SQL + bitemporal versions | Reliable audit, temporal truth and transactions | Graph as sole authority complicates temporal correction and transaction boundaries | Graph backend provides equivalent audited guarantees |
| RDF graph as projection | Rebuildable, ontology-aligned traversal | Dual-write graph risks divergence | Atomic multi-store transaction becomes feasible |
| Fabric Delta loading separate from OneLake files | File staging is not managed table creation | Direct file-only use is simpler but loses table semantics | Consumer needs files only |
| IQ tools as separate retrieval lanes | Preserve authorization and source attribution | One opaque retrieval call hides trust boundaries | Unified endpoint proves equivalent controls |
| MCP read tools and review feedback | Agent interoperability with governed correction | Agent direct write is faster but unsafe | Explicitly authorized narrowly scoped writes are required |
| One synthetic submission for smoke tests | Deterministic end-to-end regression | Large corpus needed for quality estimates | Always expand evaluation before production claim |
| No infrastructure-as-code | Existing infrastructure is assumed | IaC increases reproducibility but is out of scope | Deployment provisioning becomes requested |

## References
See `DECISIONS.md` for original ADRs, `MICROSOFT_IQ_2026_UPGRADE.md` for service-specific assumptions, and `LIVE_ACCEPTANCE.md` for validation boundaries. External Microsoft feature availability must be reverified at implementation time.
