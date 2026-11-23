# Implemented features and code map

Start with the [API workflow](API_WORKFLOW.md) for the gateway URL, role-specific credentials, curl commands and JSON bodies. The feature pages below describe what to submit, what to inspect, and how to check the result. Test files are in [tests/](../tests/).

## Follow one change through the system

| Stage | Evidence to carry forward |
| --- | --- |
| Discover and reconcile vocabulary (F001–F003) | The source references, draft digest, verified change-review digest and steward-approved bundle. Check the serving revision's digest after promotion. |
| Ingest and review a submission (F004–F006) | The run ID, source quote and locator, candidate digest, and approved fact version IDs. Use the two query clocks to reproduce a read. |
| Project the approved facts (F007, F008, F013) | The RDF archive keys, Fabric projection ID or PostgreSQL generation ID, according to the chosen destination. |
| Ask, cite and correct (F009, F010, F012) | The answer ID, source status and citations, followed by a feedback ID if review is needed. Trace a correction through F006. |
| Check delivery and evaluate results (F011) | Compare the scoped operation with its expected output and record the execution environment. Use the [API evaluation runbook](evals/API_EVALUATION.md) for repeatable checks and [live acceptance](LIVE_ACCEPTANCE.md) for tenant services. |

## Features and implementation

| Feature | Entry point and implementation | Regression coverage |
| --- | --- | --- |
| [Versioned REST and MCP gateways](APIM_DEPLOYMENT.md) | FastAPI supplies the [REST contract](../deploy/apim/openapi.json). APIM exposes the versioned REST API and the separate [MCP transport](APIM_MCP.md). | `test_public_http_contract.py`, `test_apim_rest.py`, `test_apim_mcp.py` |
| [Ontology and submission operations over HTTP](API_WORKFLOW.md) | Scoped endpoints cover authoring, release evidence, fact reads, Fabric staging and graph operations. | `test_ontology_authoring_api.py`, `test_ontology_release_api.py`, `test_operational_api.py` |
| [API evaluation](evals/API_EVALUATION.md) | Run the fixture checks, then compare the serving ontology and `POST /chat` evidence with reviewed expectations through the gateway. | Per-case report, gateway quality cases and a separate tenant acceptance record |
| [F001 Corpus ontology discovery](features/f001-corpus-ontology-discovery.md) | `POST /ontology/{kb}/discover` uses the configured model and `discovery.py` to propose evidence-backed terms. `generate` produces a reviewable draft. | `test_discovery.py`, `test_cli.py` |
| [F002 Fabric ontology and structured data](features/f002-fabric-ontology-import-and-mapping.md) | `POST /ontology/{kb}/reconcile` compares exported TTL. Submission operations `fabric` and `fabric/read` stage captured and live rows through reviewed bindings. | `test_operational_api.py`, `test_application.py`, `test_integrations.py` |
| [F003 Reconciliation and release](features/f003-semantic-reconciliation-and-release.md) | The ontology routes `generate`, `validate`, `review-change`, `verify-change` and `release` archive a draft, verify its evidence and publish a digest-bound package. | `test_ontology_authoring_api.py`, `test_ontology_release_api.py` |
| [Ontology change review](ONTOLOGY_CHANGE_REVIEW.md) | `POST /ontology/{kb}/review-change` builds evidence for a draft against the serving release. `verify-change` replays it and `release` binds the steward approval to its digest. | `test_change_review.py`, `test_change_plan.py`, `test_ontology_quality.py`, `test_rdfs_certificate.py` |
| [Tabular vocabulary discovery](ONTOLOGY_CHANGE_REVIEW.md#1-prepare-the-inputs) | `POST /ontology/{kb}/discover-table` infers a class and datatype properties from CSV headers and observed types. Pass the returned draft to `generate` with a reviewed profile. | `test_tabular_ontology.py` |
| [F004 Document ingestion](features/f004-content-understanding-ingestion.md) | `PUT …/documents/{document_id}` enters `Pipeline.stage`. The configured analyzer parses the source and the pipeline preserves raw bytes, Markdown and extraction artifacts. | `test_application.py`, `test_integrations.py` |
| [F005 Extraction and grounding](features/f005-ontology-grounded-field-extraction.md) | `GET …/reviews/{run_id}` returns the extraction candidate. `extraction.py` checks typed fields and source spans under the serving profile. `FUSION_RECOVERY_PASSES` enables bounded recovery. | `test_application.py`, `test_phase1_recovery_resolution.py` |
| [F006 Canonical facts](features/f006-canonical-bitemporal-facts.md) | `POST …/reviews/{run_id}` approves or rejects the exact candidate. `GET …/facts` queries approved versions at both times. `temporal.py` commits the batch and outbox together. | `test_temporal.py`, `test_postgres_backend.py`, `test_feedback_resolution.py` |
| [F007 RDF and SHACL](features/f007-graph-projection-and-shacl.md) | `GET …/graph` renders Turtle at both times. `POST …/graph/export` writes the snapshot and RDF history. `pipeline.py` and `graph.py` also support validation and the RDF worker. | `test_graph.py`, `test_application.py`, `test_worker.py` |
| [F008 Fabric Delta promotion](features/f008-fabric-delta-loading.md) | Stage documents through the API and export graph history when needed. The [notebook](../notebooks/promote_to_delta.py) validates the run and promotes the resulting scoped datasets to an existing Lakehouse. | `test_fabric_notebook.py` covers the pure transformation |
| [F009 Chat and evidence](features/f009-chatbot-and-source-aware-retrieval.md) | The UI, `POST /chat`, CLI and MCP call `ChatService.answer`. It uses canonical facts at the requested dates, optional Fabric snapshots, and configured Fabric, Foundry, Work and Web IQ adapters. The web path takes a separate public query. | `test_application.py`, `test_mcp.py`, `test_integrations.py` |
| [F010 MCP and feedback](features/f010-mcp-api-and-feedback.md) | MCP exposes ontology, facts, chat, feedback and configured PostgreSQL reads. `POST /feedback` records a reviewable item for a scoped answer. A correction can link back to that item. | `test_mcp.py`, `test_feedback_resolution.py` |
| [F011 Runtime and delivery](features/f011-operations-and-reliability.md) | `GET /healthz` and authenticated `GET /context` identify the running service and ontology. `worker.py` dispatches and consumes outbox events. `telemetry.py` records stage metadata. | `test_worker.py`, `test_telemetry.py`, `test_cli.py` |
| [F012 Foundry IQ](features/f012-foundry-iq-retrieval.md) | `POST /chat` with `include_foundry_iq` requests cited passages through `integrations/foundry_iq.py`; the response reports availability and source references. | `test_foundry_iq.py` |
| [F013 Persistent PostgreSQL graph](features/f013-postgresql-graph-projection.md) | `POST …/graph/rebuild` activates a PostgreSQL generation. Snapshot and neighbor GET routes check scope, both clocks and freshness. MCP and opt-in graph chat use the same projector. | `test_graph_cli.py`, `test_postgres_graph.py`, `test_graph_api.py`, `test_graph_chat.py` |
| [Identity proposals and review](IDENTITY_REGISTRY.md) | `entity_resolution.py`, `identity_registry.py` and `postgres_governance.py` offer reviewable proposals and reversible, scoped decisions. The pipeline still derives its own fact subjects. | `test_identity_registry.py`, `test_phase1_recovery_resolution.py`, `test_postgres_backend.py` |
| [Audit, lineage and evaluation](PRODUCTION_HARDENING.md) | `governance.py`, `postgres_governance.py` and `evaluation.py` provide reference ledger, lineage and deterministic quality gates. Application mutations do not all pass through these modules. | `test_governance_evaluation.py`, `test_postgres_backend.py` |
| [Package and evidence review](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision) | Verify named sources and quoted fields, compare effective claims, search approved evidence or review an exact retraction. | `test_package_completeness.py`, `test_evidence_review.py`, `test_retractions.py` |
| [Submission workflow and policy workbench](features/f009-chatbot-and-source-aware-retrieval.md) | Inspect or advance an authorized submission stage, reconcile retained history, browse a timeline and inspect a source. | `test_submission_workflow.py`, `test_policy_workbench.py` |
| [GL guideline releases and decisions](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision) | Publish a scoped threshold, attest a dated assessment and reproduce it from the retained rule and fact versions. | `test_evidence_review.py`, `test_guideline_decisions.py` |
| [Document visibility](DOCUMENT_VISIBILITY.md) | Verified single-source reads honor per-document Entra grants. Aggregate products require complete submission access. | `test_document_visibility.py` |
| [Review plans and elapsed time](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision) | Compile a bounded stage sequence into individually guarded commands. Check a completed or open cycle against an explicit duration. | `test_submission_workflow.py` |
| [Scenarios and pattern review](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision) | Inspect the hypothetical result separately from the approved baseline. A steward can accept or reject the pinned pattern supported by independent decisions. | `test_policy_scenario.py`, `test_reasoning_patterns.py` |
| [Conversation hypotheses](features/f009-chatbot-and-source-aware-retrieval.md) | Verify owner-bound citation links before connecting them with temporary, explicitly proposed relationships. | `test_conversation_hypotheses.py` |

## What to improve next

1. **Validate the live path in the order dependencies are used.** Repeat the same submission with [live acceptance](LIVE_ACCEPTANCE.md) and verify identity, storage, extraction, reviewed commit and projection before adding optional retrieval. Mocked contracts and local PostgreSQL cover different failure modes from an Azure tenant.
2. **Review production database privileges before cutover.** Confirm canonical and governance isolation along with the graph's row-level security. Cross-scope checks in application code and graph integration tests cover only part of the production deployment boundary. Use the [HorizonDB migration and role checks](HORIZONDB_MIGRATION.md).
3. **Exercise scoped graph reads in the deployed revision.** Select a policy, an approved relationship and both dates. Check that the cited assertion IDs agree with the corresponding canonical versions, then repeat after a reviewed correction. See [graph design](graph/GRAPH_PROJECTION_DESIGN.md).
4. **Expand the profile only with new acceptance criteria.** Decide how repeated policies, coverages or schedules are identified and reviewed before changing field cardinality. Existing identity and audit code can support a future integration after its authorization and write boundaries are defined.

## Insurance evidence operations

| Operation | Input and observable result | Regression evidence |
| --- | --- | --- |
| Reuse a conversion | A pinned analyzer revision and unchanged scoped source yield one stored parse across ontology releases. Each release stages a new candidate. | [Conversion reuse](../tests/test_document_parse_reuse.py) |
| Verify a document citation | A candidate digest and evidence indices return a hash-verified, bounded source excerpt. | [Document evidence](../tests/test_evidence_api.py) |
| Ask a policy question | A field question and two time coordinates return a grounded answer or an explicit abstention. | [Policy questions](../tests/test_policy_questions.py) |
| Read entity history and compare | A subject IRI and time coordinates return versions or changes in values, evidence and ontology versions. | [Entity history](../tests/test_entity_history.py) |
| Assess a hypothetical minimum | A decimal USD minimum yields a comparison against cited GL facts, or an abstention. | [Guideline assessment](../tests/test_guideline_assessment.py) |
| Publish a read-only MCP service | `FUSION_MCP_ACCESS=read-only` restricts discovery and calls to ontology, facts and available graph reads. | [MCP protocol](../tests/test_mcp.py) |
