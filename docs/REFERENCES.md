# Primary references and learning map

Service distinctions and current integration contracts were checked on **November 21, 2026**. Availability, preview status, SDK APIs, and tenant permissions can change. Use the linked primary documentation when upgrading, and record the exact version tested. The [skilling folders](../skilling/README.md) explain how each reference connects to this repository.

## Ontology and validation

| Reference | Read for |
| --- | --- |
| [RDF concepts](https://www.w3.org/TR/rdf11-concepts/) | Triples, IRIs, literals, graphs |
| [Turtle](https://www.w3.org/TR/turtle/) | Interchange syntax |
| [OWL 2 primer](https://www.w3.org/TR/owl2-primer/) | Classes, properties, formal meaning |
| [SHACL](https://www.w3.org/TR/shacl/) | Graph validation |
| [PROV-O](https://www.w3.org/TR/prov-o/) | Provenance vocabulary |
| [JSON Schema](https://json-schema.org/learn/getting-started-step-by-step) | Structured extraction contracts |

## Content Understanding and Azure OpenAI

| Reference | Read for |
| --- | --- |
| [Content Understanding overview](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/overview) | Service role and GA/preview distinction |
| [Analyzer reference](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/concepts/analyzer-reference) | Analyzer configuration and model mappings |
| [Prebuilt analyzers](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/concepts/prebuilt-analyzers) | Layout and extraction choices |
| [Analyze REST API](https://learn.microsoft.com/en-us/rest/api/contentunderstanding/content-analyzers/analyze?view=rest-contentunderstanding-2025-11-01) | Request/result contract |
| [Azure OpenAI v1](https://learn.microsoft.com/en-us/azure/foundry/openai/api-version-lifecycle) | Current endpoint and version model |
| [Structured outputs](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs) | Strict schemas and supported inference surface |

## Fabric and OneLake

| Reference | Read for |
| --- | --- |
| [Ontology Agent](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-agent) | Supported interactive discovery/operation workflow |
| [Ontology import/export](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-import-export) | TTL mappings, semantic loss, empty-item import |
| [Ontology data binding](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-bind-data) | Mapping definitions to data |
| [Ontology graph materialization](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-graph) | Optional graph and eligibility |
| [Ontology MCP](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-mcp-server) | Item-specific preview endpoint and access limitations |
| [Fabric IQ MCP](https://learn.microsoft.com/en-us/fabric/iq/connectors/fabric-iq-mcp) | GA Power BI tools, delegated identity, tool-contract versioning |
| [Agent integration choices](https://learn.microsoft.com/en-us/fabric/iq/ontology/concepts-agent-integration) | Fabric data agent, Foundry IQ, custom agent choices |
| [OneLake access](https://learn.microsoft.com/en-us/fabric/onelake/onelake-access-api) | Compatible file access APIs |
| [Lakehouse API](https://learn.microsoft.com/en-us/fabric/data-engineering/lakehouse-api) | File-to-table load surface |
| [Fabric SQL connectivity](https://learn.microsoft.com/en-us/fabric/data-warehouse/how-to-connect) | Existing SQL endpoint connections |
| [Delta concurrency](https://learn.microsoft.com/en-us/fabric/data-engineering/delta-lake-concurrency-control) | Concurrent table writes and transactional behavior |
| [Get started with Fabric IQ training](https://learn.microsoft.com/en-us/training/paths/get-started-fabric-iq/) | Guided Microsoft Learn course |

## Work IQ and Web IQ

| Reference | Read for |
| --- | --- |
| [Work IQ overview](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq) | Organizational context and API roles |
| [Work IQ MCP](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/mcp/overview) | Tool architecture and discovery |
| [Work IQ retrieval](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/mcp/retrieve) | Current vendor structured payload and source support |
| [Work IQ permissions](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/permissions) | Delegated scopes and consent |
| [Web IQ quickstart](https://learn.microsoft.com/en-us/web-iq/get-started/quickstart) | REST search request and results |
| [Web IQ authentication](https://learn.microsoft.com/en-us/web-iq/get-started/authentication) | Entra identities, AppID, API-key evaluation |
| [Web IQ FAQ](https://learn.microsoft.com/en-us/web-iq/resources/faq) | Public endpoint, usage and retention boundaries |
| [Web IQ MCP](https://learn.microsoft.com/en-us/web-iq/integrations/mcp) | Optional MCP access |

## Persistence, identity, reliability, and operations

| Reference | Read for |
| --- | --- |
| [Azure HorizonDB release notes](https://learn.microsoft.com/en-us/azure/horizondb/release-notes/release-notes#release-november-2026) | Service general availability in November 2026 |
| [Azure HorizonDB version policy](https://learn.microsoft.com/en-us/azure/horizondb/overview/version-policy) | PostgreSQL major versions and support dates |
| [HorizonDB connection endpoints](https://learn.microsoft.com/en-us/azure/horizondb/connectivity/concepts-connection-endpoints) | Primary and read-only endpoints for a HorizonDB cluster |
| [SQL temporal tables](https://learn.microsoft.com/en-us/sql/relational-databases/tables/temporal-tables) | Database-managed history versus business-effective time |
| [Blob uploads with Python](https://learn.microsoft.com/en-us/azure/storage/blobs/storage-blob-upload-python) | Object persistence and Entra authorization |
| [Azure Identity](https://learn.microsoft.com/en-us/azure/developer/python/sdk/authentication/overview) | Workload and development identity patterns |
| [Entra OBO](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-on-behalf-of-flow) | Audience-specific delegated token exchange |
| [Service Bus](https://learn.microsoft.com/en-us/azure/service-bus-messaging/service-bus-messaging-overview) | Queues and transactional messaging boundaries |
| [Dead-letter queues](https://learn.microsoft.com/en-us/azure/service-bus-messaging/service-bus-dead-letter-queues) | Failure handling and replay |
| [Messaging choices](https://learn.microsoft.com/en-us/azure/architecture/guide/technology-choices/messaging) | Service Bus versus Event Grid/Event Hubs |
| [Transactional outbox pattern](https://learn.microsoft.com/en-us/azure/architecture/databases/guide/transactional-out-box-cosmos) | Atomic state/event publication principle; example backend differs |
| [Microsoft OpenTelemetry setup](https://learn.microsoft.com/en-us/azure/azure-monitor/app/opentelemetry-enable?tabs=python) | Current new-application instrumentation |
| [Python OpenTelemetry reference](https://learn.microsoft.com/en-us/python/api/opentelemetry-python/opentelemetry-overview) | Distribution and version details |

## Application libraries and delivery

- [Official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) — check the repository's pinned version before using main-branch examples.
- [MCP security guidance](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices).
- [FastAPI](https://fastapi.tiangolo.com/tutorial/), [Pydantic](https://docs.pydantic.dev/latest/concepts/models/), [HTTPX](https://www.python-httpx.org/advanced/transports/).
- [RDFLib](https://rdflib.readthedocs.io/), [pytest](https://docs.pytest.org/en/stable/).
- [GitHub Actions Python build/test](https://docs.github.com/en/actions/tutorials/build-and-test-code/python).
- [Nebula comparison and pinned source links](NEBULA_COMPARISON.md).
