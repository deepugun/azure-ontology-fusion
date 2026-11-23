# Azure Ontology Fusion

Generate an ontology from source documents, review it against your existing vocabulary and Fabric definitions, and deploy the approved release with an authenticated API on Azure Container Apps. The service uses the release to ground extraction and stores approved, time-versioned facts and their graph projections in Azure HorizonDB running PostgreSQL 17. [Database configuration and migration](docs/HORIZONDB_MIGRATION.md)

## Change, evaluate and release the API

1. **Design the client operation.** Define its route, authorization, request, response, failure behavior and compatibility with existing clients. Review the contract diff before publishing it to APIM. [API design procedure](docs/API_DESIGN.md)
2. **Run the offline gates.** In the project's Python 3.12 environment, run `python scripts/export_openapi.py --check` and `python scripts/evaluate_api.py --output .local/evals/report.json`. Inspect each failed case and rerun after the fix. The full verification command also runs the evaluation. [Environment setup](docs/ONTOLOGY_CHANGE_REVIEW.md#1-prepare-the-inputs) · [Evaluation guide](docs/evals/API_EVALUATION.md)
3. **Evaluate the candidate through APIM.** Use a scoped reader, a synthetic submission and independently reviewed answers. Check the release digest, both time coordinates, expected values and cited evidence from the deployed model. [Gateway quality procedure](docs/evals/GATEWAY_QUALITY.md)
4. **Complete the human red-team review before promotion.** Assign a security reviewer and a domain steward. Exercise the agreed controls in the authorized tenant, record findings and retest failures. The release owner records the disposition alongside the automated reports. [Human review and stop criteria](docs/evals/RED_TEAM_CASES.md)

## Use the application through API Management

1. **Publish the gateway.** Deploy a private Azure Container Apps backend with an initial steward-approved ontology. Publish the REST contract into your existing Azure API Management instance. The browser and REST clients share `https://<gateway>/ontology-fusion/v1`. Configure the separate MCP transport at `https://<gateway>/ontology-fusion/mcp` for agent clients. [Backend deployment](docs/AZURE_DEPLOYMENT.md) · [REST gateway](docs/APIM_DEPLOYMENT.md) · [MCP gateway](docs/APIM_MCP.md)
2. **Generate and review a change.** Send Markdown or CSV to the discovery API, generate a draft against the active release, validate the extraction contract, and inspect the change report and witness. The steward publishes the exact verified candidate. Promote a Container Apps revision to serve it. [Follow the API workflow](docs/API_WORKFLOW.md)
3. **Use the approved vocabulary.** Ingest documents, review candidate facts, read approved facts at both requested dates, traverse the graph, and chat with source citations through the same gateway. The API authorizes the caller against the requested knowledge base and role. [OpenAPI contract](deploy/apim/openapi.json) · [Tenant acceptance](docs/LIVE_ACCEPTANCE.md)

4. **Review the submission and its decision.** Check the document package, compare competing claims, track the review, assess a steward-approved threshold and replay the original decision after a correction or withdrawal. [Step-by-step review workflow](docs/API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision) · [Document visibility](docs/DOCUMENT_VISIBILITY.md)

The CLI also supports first-release bootstrap, build-time checks and trusted operator jobs. [CLI release procedure](docs/ONTOLOGY_CHANGE_REVIEW.md)

## How agents use the release

The Azure runtime loads `ontology.ttl` and `profile.json` from `FUSION_ONTOLOGY_DIR` and verifies the approved manifest and generated contracts at startup. Extraction uses the field descriptions and JSON Schema. Chat combines the profile with evidence from scoped reads. An authorized agent can inspect the active version, SHA-256 digest, fields and relationships through the MCP tool `get_ontology` or HTTP `GET /ontology/{knowledge_base}`. Both return the application profile summary. The complete RDF vocabulary is in the release’s Turtle file. Agents can also search approved evidence and evaluate a pinned guideline through the read-only MCP profile. [Agent tools and scopes](docs/APIM_MCP.md)

## Application and operations

- [Implemented feature map](docs/FEATURE_CATALOG.md) links each entry point to code and tests.
- [Architecture](docs/ARCHITECTURE.md) describes extraction, review, bitemporal facts and evidence-backed chat.
- [Graph operations](docs/graph/OPERATIONS.md) covers PostgreSQL generations, snapshots and bounded traversal.
- [Configuration](.env.example) lists the environment variables read by the application. [Fabric handoff](docs/FABRIC_HANDOFF.md) covers staging and table promotion.
- [Contributor walkthrough](docs/WALKTHROUGH.md) and [verification](verification/FOLLOW_ALONG_RESULTS.md) cover the regression workflow.

[Compare all 69 Nebula Insurance Brain features](docs/NEBULA_COMPARISON.md), inspect the [verification results](verification/NEBULA_RESULTS.md), or [follow the policy evidence workflow through APIM](docs/API_WORKFLOW.md#4-verify-evidence-and-compare-a-policy-over-time).
