# Azure Ontology Fusion

Generate an ontology from source documents, review it against your existing vocabulary and Fabric definitions, and deploy the approved release with an authenticated API on Azure Container Apps. The service uses the release to ground extraction and stores approved, time-versioned facts in PostgreSQL.

## Use the application through API Management

1. **Publish the gateway.** Deploy a private Azure Container Apps backend with an initial steward-approved ontology. Publish the REST contract into your existing Azure API Management instance. The browser and REST clients share `https://<gateway>/ontology-fusion/v1`. Configure the separate MCP transport at `https://<gateway>/ontology-fusion/mcp` for agent clients. [Backend deployment](docs/AZURE_DEPLOYMENT.md) · [REST gateway](docs/APIM_DEPLOYMENT.md) · [MCP gateway](docs/APIM_MCP.md)
2. **Generate and review a change.** Send Markdown or CSV to the discovery API, generate a draft against the active release, validate the extraction contract, and inspect the change report and witness. The steward publishes the exact verified candidate. Promote a Container Apps revision to serve it. [Follow the API workflow](docs/API_WORKFLOW.md)
3. **Use the approved vocabulary.** Ingest documents, review candidate facts, read approved facts at both requested dates, traverse the graph, and chat with source citations through the same gateway. The API authorizes the caller against the requested knowledge base and role. [OpenAPI contract](deploy/apim/openapi.json) · [Tenant acceptance](docs/LIVE_ACCEPTANCE.md)

The CLI also supports first-release bootstrap, build-time checks and trusted operator jobs. [CLI release procedure](docs/ONTOLOGY_CHANGE_REVIEW.md)

## Application and operations

- [Implemented feature map](docs/FEATURE_CATALOG.md) links each entry point to code and tests.
- [Architecture](docs/ARCHITECTURE.md) describes extraction, review, bitemporal facts and evidence-backed chat.
- [Graph operations](docs/graph/OPERATIONS.md) covers PostgreSQL generations, snapshots and bounded traversal.
- [Configuration](.env.example) lists the environment variables read by the application. [Fabric handoff](docs/FABRIC_HANDOFF.md) covers staging and table promotion.
- [Contributor walkthrough](docs/WALKTHROUGH.md) and [verification](verification/FOLLOW_ALONG_RESULTS.md) cover the regression workflow.
