# Operations and local learning runbook

Use the exact commands in [README.md](../README.md); this runbook explains the resulting state and recovery decisions. There is no infrastructure deployment in this repository.

## Local run

Create a Python virtual environment, install the project and test dependencies, and run the required tests. Then run:

```bash
ontology-fusion demo --output .local/demo
ontology-fusion --data .local/demo serve --port 8000
```

The demo uses the one synthetic submission and its paired Fabric row. It runs application code with deterministic parsing/model substitutes, reviews the sample using an explicitly synthetic principal, records approved facts, stages an endorsement correction, creates graph artifacts, and exercises chat/feedback. It does not contact cloud services.

The UI should make the ontology release, source statuses, time coordinates, citations, and answer mode visible. Compare a business date before the endorsement with one after it, then compare knowledge times before and after the correction was recorded.

Use a fresh output directory when you want a completely new rehearsal. Do not casually delete a directory containing live artifacts or a database. Re-running an existing completed demo can return its existing report; that is reuse, not evidence of a new execution.

## Application components to inspect

| Component | Code |
| --- | --- |
| Shared types and scoping | `contracts.py`, `auth.py` |
| Ontology/profile compilation | `ontology.py`, `ontology/baseline/` |
| Grounded extraction | `extraction.py`, `integrations/foundry.py` |
| Ingestion/review/correction | `pipeline.py` |
| Artifacts | `archive.py`, `integrations/storage.py` |
| Canonical history | `temporal.py`, `sql/002_postgresql_canonical_facts.sql` |
| RDF and outbox projection | `graph.py`, `worker.py` |
| Fabric source reads | `integrations/fabric_sql.py` |
| IQ tools | `integrations/iq.py`, `integrations/web_iq.py` |
| Chat/UI/MCP | `chat.py`, `api.py`, `mcp_server.py`, `web/index.html` |
| Composition | `runtime.py` |
| Fabric tables | `notebooks/promote_to_delta.py` |

Python paths are under `src/ontology_fusion/` unless another root is shown.

## A normal ingestion

1. Authenticate the caller and authorize knowledge-base scope.
2. Pin the approved ontology/profile digest and analyzer identity.
3. Preserve raw bytes and derive a deterministic run identity.
4. Analyze content, preserve the result and Markdown, then extract under the approved schema.
5. Validate field values, evidence, policy interval, and SHACL graph constraints.
6. Store a blocked or review-required candidate with its digest and expected slot revisions.
7. An authorized reviewer approves or rejects that exact candidate.
8. Commit the approved facts and outbox events transactionally.
9. Publish/rebuild projections and record the resulting graph identity.

The same stable entity/predicate mapping is used for the paired Fabric structured candidate. A corroborating source can add evidence without silently discarding the document's provenance. A conflicting source requires a decision; recency alone does not establish authority.

## Correcting a fact

Feedback points to a problem; it does not perform a correction. Stage a replacement with a supported predicate, exact source evidence, and business-effective date. The current supplied profile limits correction to the supported field semantics. Changing identity, currency, or the policy interval can require fresh ingestion/review rather than a narrow value correction.

Approve the new candidate digest separately. Query both time dimensions afterward. The old recorded version must still be available. If a reviewer encounters a stale revision, refresh/review the new state; do not force an overwrite simply to pass the command.

## Releasing an ontology

Generate corpus proposals and import the Fabric definition snapshot. Reconcile conflicts while preserving original IRIs. Review the profile together with its vocabulary; a hand-edited profile that disagrees with the ontology must fail compilation.

An authorized ontology steward approves the exact bundle digest. The release includes ontology, profile, shapes, extraction schema, manifest, and reviewer reference. Release into a new immutable directory/version. Hosted configuration should point to the reviewed release, not a mutable draft folder.

The sample baseline is a teaching fixture. Synthetic approval in the demo is not real business stewardship. Promotion of a newly discovered property requires both semantic review and executable-profile design.

## Recovery table

| Failure | Inspect first | Correct recovery |
| --- | --- | --- |
| Analyzer operation timeout | Operation ID, final status, polling budget | Resume/check supported operation; avoid treating pending as success |
| Model schema or evidence failure | Preserved Markdown, response, contract digest | Fix contract/prompt/source issue and stage a new candidate |
| Review digest mismatch | Candidate and ontology digest | Review the current candidate; do not reuse old approval |
| SQL concurrency conflict | Current slot revision and competing commit | Rebase the proposed correction on current history |
| Duplicate delivery | Command/event identity | Return/reuse the existing logical result |
| Blob key collision | Existing and proposed content hashes | Preserve both identities; do not overwrite different bytes |
| Projection failure | Outbox event, canonical history | Replay/rebuild projection without extracting again |
| IQ authentication failure | Audience, delegated scope, tenant policy | Report unavailable; fix correct identity path |
| Empty external results | Provider terminal status/result count | Report no results; do not fabricate evidence |
| Fabric graph disagreement | Projection ID, valid/known time, refresh | Query the correct versioned view and refresh deliberately |

## Existing cloud environment

Use [LIVE_ACCEPTANCE.md](LIVE_ACCEPTANCE.md). Load the application SQL schema into the existing intended database, configure the analyzer, and set environment variables without committing secrets. Set `FUSION_CREDENTIAL_MODE=developer` for the explicit Azure CLI credential path after signing into the configured tenant. Hosted mode uses managed identity; a workstation does not automatically have one. Live CLI user authorization additionally requires an API-audience token and granted application roles.

For Fabric, distinguish raw artifact publication, Delta table promotion, ontology import/binding, and native graph materialization. The notebook loads application tables but does not create a Fabric ontology or Graph item. Historical graph tables must be filtered by projection and both time dimensions; raw historical unions are not current truth.

## Monitoring and maintenance

Track ingestion failures, blocked candidates, review age, stale-write conflicts, outbox age, projection failures, provider latency, and unavailable chat sources. Inspect content-free correlation metadata before enabling more intrusive diagnostics. Confirm retention and restore behavior for the actual stores.

Future automated research should produce tested PRs. Follow [DOT_MAINTENANCE.md](DOT_MAINTENANCE.md); no recurring job is currently enabled by this codebase.
