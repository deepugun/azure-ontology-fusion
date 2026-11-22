# End-to-end execution, ownership, and operations

```mermaid
flowchart TD
  A[PDF + source identity] --> B[Content Understanding]
  B --> C[Markdown + source evidence]
  C --> D[Corpus ontology proposals]
  E[Fabric ontology TTL + mappings] --> F[Semantic reconciliation]
  D --> F
  F --> G{Steward approval}
  G -->|Approved| H[Versioned TTL + profile + SHACL]
  G -->|Rejected| X[Audit and rejection]
  H --> I[Ontology-grounded extraction]
  C --> I
  I --> J[Evidence validation + assertion review]
  E --> K[Structured observations]
  K --> J
  J --> L{Independent fact commit}
  L -->|Approved| M[Canonical SQL bitemporal versions]
  L -->|Denied| X
  M --> N[Transactional outbox]
  N --> O[RDF graph projection]
  M --> P[Chatbot + MCP]
  O --> P
  Q[Fabric IQ / Foundry IQ / Work IQ / Web IQ] --> P
  P --> R[Feedback review]
  R --> J
```

## Main operational trace
1. Ingest exactly one synthetic submission with a stable source ID and hash.
2. Preserve PDF, Content Understanding response, Markdown, and source references.
3. Produce corpus concept proposals and ingest Fabric-exported ontology candidates.
4. Reconcile; only an approved release can be used for field extraction.
5. Generate model output constrained by the released profile, verify quotes/offsets, and create assertions.
6. Resolve business identities and FactSlots; authorize and commit temporal fact versions independently.
7. Write outbox records transactionally; project approved versions into RDF and Fabric consumer views.
8. Resolve chatbot questions with valid-at/known-at coordinates and optional IQ evidence lanes.
9. Record feedback with source/release context; route to the proper governance workflow.

## Troubleshooting by symptom
- **Missing extracted field:** check Markdown text, ontology profile, model response, evidence alignment and review queue.
- **Duplicate concepts:** inspect proposal fingerprints, namespace definitions, and steward decisions.
- **Fabric mismatch:** inspect source key, policy period, coverage basis, mapping release and semantic model changes.
- **Incorrect historical answer:** inspect valid/recorded intervals, expected version and commit audit.
- **Graph missing facts:** inspect canonical version, outbox cursor, projection retries and SHACL errors.
- **IQ answer lacks citations:** reject that source and inspect retrieval contract; do not manufacture references.
- **Permission denied:** inspect user delegation, token audience, tool allowlist and tenant/workspace roles without logging secrets.

## Operational acceptance
Run `python scripts/verify.py --output .local/verification-governance` in a clean environment. Record each tool's exit status. Then execute `docs/LIVE_ACCEPTANCE.md` in the authorized tenant. Local tests, mocks and diagrams are not substitutes for these checks.
