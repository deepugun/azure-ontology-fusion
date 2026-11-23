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
  G -->|Conflict or missing approval| X[Revise draft and review again]
  H --> I[Ontology-grounded extraction]
  C --> I
  I --> J[Evidence validation + assertion review]
  E --> K[Structured observations]
  K --> J
  J --> L{Approve exact candidate?}
  L -->|Approved| M[Azure HorizonDB bitemporal fact versions]
  L -->|Rejected| V[Rejected review receipt]
  M --> N[Transactional outbox]
  N --> O[RDF graph projection]
  M --> P[Chatbot + MCP]
  M --> S[Scoped PostgreSQL graph]
  S -->|Optional graph query| P
  Q[Fabric IQ / Foundry IQ / Work IQ / Web IQ] --> P
  P --> R[Feedback review]
  R --> J
```

## Trace one request through the service

1. A steward submits source Markdown or table metadata through the KB's discovery API. The PDF analyzer and Markdown discovery are distinct operations. Supply the reviewed Markdown and source IDs explicitly.
2. Reconcile exported Fabric definitions, generate and validate a draft, then review its change against the active release. Preserve the release evidence and deploy the approved bundle to the serving revision. [Authoring and release requests](API_WORKFLOW.md)
3. An ingester submits the PDF and inspects the returned candidate. Compare source quotes with the preserved Markdown, check the ontology digest and record the run ID. The approver accepts or rejects the exact digest.
4. Approval commits facts and outbox events. Read approved values at the selected business and knowledge time. Export RDF or rebuild the PostgreSQL graph for that scope. Stage Fabric tables through the separately operated notebook when needed.
5. A reader asks `POST /chat` for a cited answer and checks its evidence, ontology digest and both times. Answer-linked feedback can lead to a new reviewed candidate. [Operations and recovery](OPERATIONS.md)

## Troubleshooting by symptom
- **Missing extracted field:** check Markdown text, the ontology profile, archived field observations, evidence alignment and candidate errors.
- **Duplicate concepts:** inspect proposal fingerprints, namespace definitions, and steward decisions.
- **Fabric mismatch:** inspect source key, policy period, coverage basis, mapping release and semantic model changes.
- **Incorrect historical answer:** inspect valid/recorded intervals, expected version and commit receipt.
- **Graph missing facts:** inspect canonical version, outbox cursor, projection retries and SHACL errors.
- **IQ answer lacks citations:** reject that source and inspect retrieval contract; do not manufacture references.
- **Permission denied:** inspect user delegation, token audience, tool allowlist and tenant/workspace roles without logging secrets.

## Operational acceptance

Run `python scripts/verify.py --output .local/verification-governance` to check the build, tests, fresh replay and offline API evaluation. Inspect `api-evaluation.json` for case results. Use independently reviewed cases for the gateway evaluation, then record the observations from actual identity, storage, model, database and worker services in the tenant. [Evaluation procedure](evals/API_EVALUATION.md) · [Live acceptance](LIVE_ACCEPTANCE.md)
