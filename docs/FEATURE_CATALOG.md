# Feature catalog and specification index

This catalog inventories requested enterprise capabilities. **A specification is not evidence of completed code or live deployment.** The implementation source of truth is `CAPABILITIES.md`, tests, and `LIVE_ACCEPTANCE.md`.

| ID | Feature | Specification |
|---|---|---|
| F001 | Corpus ontology discovery | [Read](features/f001-corpus-ontology-discovery.md) |
| F002 | Fabric ontology import and mapping | [Read](features/f002-fabric-ontology-import-and-mapping.md) |
| F003 | Semantic reconciliation and release | [Read](features/f003-semantic-reconciliation-and-release.md) |
| F004 | Content Understanding ingestion | [Read](features/f004-content-understanding-ingestion.md) |
| F005 | Ontology-grounded field extraction | [Read](features/f005-ontology-grounded-field-extraction.md) |
| F006 | Canonical bitemporal facts | [Read](features/f006-canonical-bitemporal-facts.md) |
| F007 | Graph projection and SHACL | [Read](features/f007-graph-projection-and-shacl.md) |
| F008 | Fabric Delta loading | [Read](features/f008-fabric-delta-loading.md) |
| F009 | Chatbot and source-aware retrieval | [Read](features/f009-chatbot-and-source-aware-retrieval.md) |
| F010 | MCP API and feedback | [Read](features/f010-mcp-api-and-feedback.md) |
| F011 | Operations and reliability | [Read](features/f011-operations-and-reliability.md) |
| F012 | Foundry IQ retrieval | [Read](features/f012-foundry-iq-retrieval.md) |
| F013 | PostgreSQL graph generations and traceable traversal | [Read](features/f013-postgresql-graph-projection.md) |

## Definition of done
Each feature requires code review, contract validation, authorization tests, negative cases, observability, updated ADRs and documentation, and a recorded verification result. Live integration is a separate gate.
