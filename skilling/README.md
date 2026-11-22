# Skilling: learn the system by following one submission

Start with a reader's question about one submission. Read the active ontology, query the approved facts at two dates and compare the answer's citations to its evidence. For a local synthetic run, use the [walkthrough](../docs/WALKTHROUGH.md). For an existing authorized gateway, use the [API workflow](../docs/API_WORKFLOW.md).

## A practical learning route

| Stage | Exercise | Checkpoint |
| --- | --- | --- |
| Read | Follow [one submission](00-one-submission/README.md) and [the HTTP contract](01-python-api/README.md). | Match a cited coverage limit to the fact's source, valid time and recorded time. |
| Author | Use [ontology standards](02-ontology/README.md) and [discovery](18-competitive-ontology-discovery/README.md) to follow one draft to its review. | Explain how source evidence, candidate digest and steward decision relate. |
| Evaluate | Run the [API evaluation](../docs/evals/API_EVALUATION.md) against the local fixture, then study [testing and delivery](16-testing-github/README.md). | Identify an observed authorization decision and a temporal result. Distinguish what the fixture exercised from what needs a tenant. |
| Operate | Use [live acceptance](../docs/LIVE_ACCEPTANCE.md) with an authorized test deployment. | Record the environment, release digest and dated evidence for each service exercised. |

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
| [18 — Ontology discovery](18-competitive-ontology-discovery/README.md) | Source-grounded proposals, evidence checks and steward review |
| [19 — Foundry IQ](19-foundry-iq-knowledge-graphs/README.md) | Knowledge-base retrieval and source permissions |
| [20 — Iterative extraction](20-iterative-extraction-and-entity-resolution/README.md) | Recovery of missing fields and reviewable entity matches |
| [21 — PostgreSQL graph projections](21-postgresql-graph-projections/README.md) | Canonical foreign keys, generations, temporal queries, graph traversal, locks, RLS, recovery and a focused lab |

Each folder explains the mechanism, the design choice and its alternative, the code to inspect, an exercise, and primary references. Code paths below are relative to the repository root. The [API workflow](../docs/API_WORKFLOW.md) lists the serving routes and roles. [Capabilities](../docs/CAPABILITIES.md) separates executable code from tenant-dependent integration.

## Five questions to keep asking

1. Is this a definition, a source observation, an approved fact, or a retrieved excerpt?
2. Which exact source supports it?
3. Which ontology release gives it meaning?
4. At what business time and knowledge time does it apply?
5. Which authenticated principal may read or change it?

If you can answer all five for a field in the chatbot, you understand the main architecture.
