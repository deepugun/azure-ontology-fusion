# Capability and validation boundaries

For revision-specific results, inspect the [application-validation workflow](https://github.com/deepugun/azure-ontology-fusion/actions/workflows/ci.yml) and its evaluation artifact. “Implemented” describes code that exists; it is not evidence that an external service has been exercised. The deliverable has an executable application core and tenant-dependent integrations. It is not a certification of enterprise production readiness.

## Application surfaces

| Requirement | Implementation boundary | What a local run establishes | What still needs tenant evidence |
| --- | --- | --- | --- |
| Versioned REST and MCP gateways | OpenAPI import, Entra bearer validation, public MCP discovery and original token forwarding | Contract checks, scoped HTTP workflow, simulated APIM management calls and MCP protocol tests | Live policy import, gateway routing, backend isolation and downstream delegated retrieval |
| API quality and defensive assurance | In-process HTTP evaluations, APIM gateway-quality runner, operator-led red-team review | Labeled synthetic fixture checks for clocks, evidence, scope and approval decisions | Deployed model accuracy, delegated access, tenant controls and human review evidence. [Run the evaluation](evals/API_EVALUATION.md) |
| Ontology change review | Python compares bundles, checks quality, and verifies derivations under six RDFS rules. Steward approval can bind the exact comparison digest. | Reproducible evidence, tamper detection and digest-bound release | Steward identity, release packaging and rollout in the tenant |
| Corpus ontology discovery | Evidence-backed proposal generation and review | Proposal/IRI/evidence validation | Live model quality and document coverage |
| Fabric ontology baseline | Exported TTL import and reconciliation | Parsing, conflicts, supported semantics | Actual agent output, binding accuracy, preview access |
| Content Understanding | Analyzer create, binary analysis, bounded polling | Request/response and failure contracts with mocks | Analyzer creation and analysis on configured resource |
| Markdown field extraction | Approved profile → strict JSON Schema → validated observations | Source hashes, exact evidence, field/type validation | Actual deployment support, accuracy, latency, cost |
| Raw and extracted artifacts | Local/Blob/OneLake archive interfaces | Immutable identity and pipeline replay | Azure writes, role assignments, network and retention |
| Canonical facts | Azure HorizonDB for PostgreSQL as the production store for reviewed, bitemporal facts | Interval splitting, historical reads and idempotency on disposable PostgreSQL | HorizonDB cluster version, TLS and database role, concurrency, failover and restore. [Tenant procedure](HORIZONDB_MIGRATION.md) |
| Knowledge graph | RDF export and PostgreSQL generations with scoped HTTP/MCP reads and opt-in chat traversal | Canonical version provenance, freshness checks, atomic activation, bounded traversal and local RLS | Hosted authentication and workload scale, Fabric loading, binding and materialization |
| Fabric structured data | Approved mappings/snapshots, reviewed fact candidates, and read adapters | Same ontology/SHACL, corroborating evidence, scope and source status | Tenant SQL/MCP permissions and real query results |
| Work IQ | Delegated MCP retrieval adapter | Current structured-result parsing and error paths | User consent, billing/policy, permission trimming |
| Web IQ | Public search adapter, transient evidence | Request contract and citation mapping | AppID access, permitted query flow, live results |
| Chatbot | Ontology context, time-aware facts, source evidence/status | End-to-end evidence presentation and feedback | Live LLM and multi-source answer evaluation |
| MCP server | Governed application tools | Protocol/tool behavior in local tests | Hosted OAuth discovery and allowed clients |
| Feedback | Answer-linked review items and correction staging | No direct canonical mutation, traceability | Review operations and enterprise stewardship process |
| Worker/outbox | Existing Service Bus runtime boundary | Duplicate/failure semantics at injected seams | Broker lock renewal, delivery, DLQ and recovery |
| Monitoring | Structured telemetry and optional Azure export | Safe metadata and stage instrumentation | Application Insights delivery and alerts |

The submission review API checks named documents and required evidence, compares pinned candidate claims, searches time-scoped approved facts and tracks review stages. A steward can publish an organizational GL minimum. An approver can attest the five supporting facts and a reader can replay that decision after a governed withdrawal. Source-restricted readers can verify individual document citations. Mixed-source results require aggregate grants when the visibility policy is configured. The supplied threshold in the test suite is synthetic. Tenant permission mapping, live extraction accuracy and the organization's own guideline authority require acceptance. [Review workflow](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision) · [Visibility policy](DOCUMENT_VISIBILITY.md)

The workbench also browses outgoing graph edges. A typed review plan compiles into individually authorized API commands. Callers can check elapsed review time and compare a hypothetical GL amount against its approved baseline. Separate APIs build temporary citation hypotheses and record a steward's review of a recurring assessment pattern. The pgvector, graph-heat and positive-join experiments run only as operator qualifications. [Review procedure](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision) · [Qualification results](NEBULA_COMPARISON.md)

## Explicit scope of the supplied extraction profile

The profile is intentionally bounded: **one policy, one coverage, eight fields, three entity types, two relationships per submission**. It is not a generic multi-document insurance extraction engine. It does not perform fuzzy global entity resolution, arbitrary OWL reasoning, or automatic ontology stewardship.

The corpus discovery path proposes vocabulary; it is not permission to deploy the proposals. Fabric TTL import is not a lossless universal OWL compiler. Source mapping is a separate artifact. Current and historical facts are distinct from current live IQ retrieval results.

## Validation labels

- **Core-tested:** Deterministic code ran against local fixtures and meaningful mutations.
- **Contract-tested:** The adapter sent/parsed expected requests through mocks; the provider was not contacted.
- **Live-verified:** A dated, authenticated run against a named tenant/resource succeeded and produced retained nonsecret evidence.
- **Not configured:** Required endpoint, service, identity, or source mapping was not supplied.

Do not convert “contract-tested” into “live-verified” in a progress report. A passing local suite should be accompanied by its command and result, not an invented Azure deployment claim.

## What is not automatically done

The repository does not provision Azure/Fabric infrastructure, enable tenant previews, grant consent, select billing policies, or silently update an existing Fabric ontology. Uploading OneLake files does not register managed tables. The operator must complete the documented Fabric handoff and validate its outputs.

No recurring Dot job is scheduled. [The maintenance guide](DOT_MAINTENANCE.md) describes a future authorized PR workflow.

## Production acceptance

Use [LIVE_ACCEPTANCE.md](LIVE_ACCEPTANCE.md). At minimum, verify the same single submission across the configured services, check role separation and source visibility, replay a delivery, apply and query a correction, inspect graph provenance, and record which live sources were unavailable. Performance, resilience, security, and extraction-accuracy evaluation beyond that sample remain distinct work.
