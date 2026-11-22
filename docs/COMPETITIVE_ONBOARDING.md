# Competitive onboarding: ontology induction and governed evolution

## Review vocabulary proposals through the API

Start with the [API workflow](API_WORKFLOW.md) using a test knowledge base and an authorized Ontology.Steward. The application compares source-grounded proposals with the serving release. Fabric vocabulary and business facts have their own inputs and review steps.

| Step | Operation | What to evaluate |
| --- | --- | --- |
| 1. Supply a source | `POST /ontology/{kb}/discover` accepts Markdown and stable source IDs using a configured model. For a deterministic CSV exercise, use `discover-table`. | For Markdown, check each proposed term against its exact quote and character offsets. For CSV, check the headers, observed column types and row counts. |
| 2. Inspect alignment | Read the discovery response. When comparing a Fabric export to corpus Turtle, send both to `reconcile`. | Distinct full IRIs retain their identities. Inspect incompatible definitions and the list of constructs requiring Fabric projection review. |
| 3. Generate a draft | Send the entire discovery or reconciliation result in the `discovery` field of `POST /ontology/{kb}/generate`. | Read the generation status, conflicts and provenance. Record the immutable draft digest. |
| 4. Evaluate the profile | Send `ontology_ttl` and `profile` from an executable draft to `validate`. Run `review-change` on its draft digest. | Check field meaning, datatypes, shapes, quality findings and the change report. A structurally valid field can still represent the wrong business concept. |
| 5. Decide on the exact candidate | Use `verify-change` and the steward release procedure after review. | Match the approved candidate and review digests to the verified result. Retain the release receipt. The serving revision changes through the deployment process. |

Run the local authoring and release HTTP tests, then inspect the API evaluation report. Compare an accepted proposal, a conflict that needs a steward decision, and a request with insufficient authorization. Save the observed response status and resulting state for each. [Authoring tests](../tests/test_ontology_authoring_api.py) · [Release tests](../tests/test_ontology_release_api.py) · [API evaluation](evals/API_EVALUATION.md)

## Comparing discovery approaches

FalkorDB's GraphRAG SDK describes corpus-based discovery and suggestions for schema extensions. This project uses Microsoft Foundry for Markdown discovery, RDFLib for Turtle, and the application release API for steward decisions. Compare approaches on the same authorized, labeled inputs and record source coverage, unsupported proposals and disagreements by full IRI. The single-submission rehearsal exercises the workflow. Corpus-wide accuracy requires a separately labeled corpus. [FalkorDB GraphRAG SDK](https://github.com/FalkorDB/GraphRAG-SDK) · [GraphRAG documentation](https://docs.falkordb.com/graphrag)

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
- Require an authenticated steward decision for the verified ontology release. Review repository implementation changes through pull requests.

## Resource limits and operational safety

`DiscoveryConfig` now requires positive document count, total character, per-document character, and per-document candidate budgets. Inputs over these budgets fail before aggregation (and document-size checks occur before model calls). Defaults: 100 documents, 1,000,000 total characters, 100,000 characters per document, and 500 distinct candidates per document. These are application safeguards, not a substitute for Foundry request timeouts, model output-token limits, tenant quotas, or authorization. See `docs/ENGINEERING_REVIEW.md` for verification status and remaining risks.
