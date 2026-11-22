# Skilling: learn the system by following one submission

The fastest route is to understand one record all the way through the system, then learn the service boundaries. You do not need to master every Azure product before running the local demonstration.

## A practical learning route

| Time budget | Read and do | What you should be able to explain |
| --- | --- | --- |
| First 30 minutes | Run the README's local demo, inspect its artifacts, read modules 00 and 02 | Where the ontology is, what a field extraction is, where the graph comes from |
| Next 45 minutes | Modules 03, 04, 07, 08 | Why Markdown is preserved, how schema grounding works, what bitemporal means |
| Next 45 minutes | Modules 06, 10, 11, 12, 13 | How the chatbot uses Fabric, Work IQ, and Web IQ without confusing their authority |
| Next 60 minutes | Modules 01, 05, 09, 14, 15, 16 | How to change, secure, operate, and test the code |
| Tenant-backed lab | [Live acceptance](../docs/LIVE_ACCEPTANCE.md) | Which cloud paths work in your actual tenant |

The times are suggested study blocks, not promises of mastery. Stop after each exercise and explain the result in your own words. Understanding why a failed test matters is more useful than memorizing every SDK method.

## Technology map

| Module | Technology and purpose |
| --- | --- |
| [00 — One submission](00-one-submission/README.md) | Whole-system vocabulary and artifact trail |
| [01 — Python and API contracts](01-python-api/README.md) | Python, FastAPI, Pydantic, HTTPX, JSON Schema |
| [02 — Ontology standards](02-ontology/README.md) | RDF, Turtle, OWL, SHACL, RDFLib, schema compilation |
| [03 — Content Understanding](03-content-understanding/README.md) | Analyzer creation, analysis, polling, Markdown |
| [04 — Azure OpenAI](04-azure-openai/README.md) | Structured extraction and grounded answer generation |
| [05 — Artifact storage](05-storage/README.md) | Blob Storage, ADLS, content hashes, OneLake Files |
| [06 — Fabric](06-fabric/README.md) | Ontology Agent, bindings, TTL interchange, data and ontology MCP |
| [07 — PostgreSQL and time](07-bitemporal/README.md) | FactSlot, valid time, recorded time, transactions, SQLite development |
| [08 — Knowledge graph](08-knowledge-graph/README.md) | Entity IRIs, properties, evidence, graph projection |
| [09 — Messaging](09-service-bus/README.md) | Service Bus, workers, idempotency, transactional outbox |
| [10 — Identity](10-identity/README.md) | Entra, managed identity, OBO, application roles, Key Vault |
| [11 — MCP](11-mcp/README.md) | MCP server/client, tool discovery, Streamable HTTP, transport security |
| [12 — Work IQ](12-work-iq/README.md) | Permission-aware Microsoft 365 evidence |
| [13 — Web IQ](13-web-iq/README.md) | Fresh public web grounding and citations |
| [14 — Chat and feedback](14-chat-feedback/README.md) | Evidence federation, browser UI, feedback review |
| [15 — Observability](15-observability/README.md) | OpenTelemetry, Azure Monitor, structured diagnostics |
| [16 — Testing and delivery](16-testing-github/README.md) | pytest, contract tests, GitHub Actions, maintenance PRs |
| [17 — Spark and Delta](17-spark-delta/README.md) | Fabric notebook transformation, scoped tables, idempotent Delta MERGE |
| [21 — PostgreSQL graph projections](21-postgresql-graph-projections/README.md) | Canonical foreign keys, generations, temporal queries, graph traversal, locks, RLS, recovery and a focused lab |

Each folder explains the mechanism, the design choice and its alternative, the code to inspect, an exercise, and primary references. Code paths below are relative to the repository root. The root README is authoritative for commands and enabled modes. [Capabilities](../docs/CAPABILITIES.md) separates executable code from tenant-dependent integration.

## Five questions to keep asking

1. Is this a definition, a source observation, an approved fact, or a retrieved excerpt?
2. Which exact source supports it?
3. Which ontology release gives it meaning?
4. At what business time and knowledge time does it apply?
5. Which authenticated principal may read or change it?

If you can answer all five for a field in the chatbot, you understand the main architecture.
