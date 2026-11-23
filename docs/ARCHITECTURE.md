# Architecture: governed ontology, evidence, time, and conversation

This project implements a Microsoft-first application architecture over infrastructure that already exists. It separates **business meaning**, **claims extracted from sources**, **approved facts**, and **retrieval results**. That separation makes the two ontology discovery paths, historical questions, and human feedback compatible.

Use [the repository README](../README.md) for executable commands and [the skilling map](../skilling/README.md) for the shortest learning route. Read [capabilities and acceptance](CAPABILITIES.md) before treating a local successful run as evidence about an Azure tenant.

Clients enter through Azure API Management. REST requests go to FastAPI and streamable MCP requests go to the MCP host. Both use the serving release and enforce Entra roles and knowledge-base grants. Blob Storage holds draft, review and release packages. Azure HorizonDB for PostgreSQL holds canonical fact versions and their derived graph generations. Publishing a package and promoting a serving revision are separate operations. [API workflow](API_WORKFLOW.md)

## 1. The six objects to keep distinct

| Object | Example | Authority and lifecycle |
| --- | --- | --- |
| Ontology definition, or TBox | A `Policy` can have a `Coverage`; a limit has a business basis and currency | Governed versioned release, serialized as Turtle |
| Extraction contract | Allowed properties, JSON types, required evidence, supported qualifiers | Compiled from an approved ontology/profile; pinned per run |
| Source artifact | Submission PDF, analyzer result, Markdown, Fabric snapshot | Preserved with identifiers and hashes |
| Candidate assertion | “The document says the each-occurrence limit is USD 2 million” | Evidence-backed claim, subject to review |
| Canonical fact version | Approved limit during a business interval, as recorded at a given time | Transactional bitemporal store |
| Retrieval evidence | Work IQ excerpt or current Web IQ result | Evidence for a response; not automatically a business fact |

An ontology is not a database of all customer facts. A graph is not proof of accuracy. JSON Schema makes model output parseable; it does not verify that a source supports a value. The application checks these boundaries separately.

## 2. Two discovery paths, one reviewed vocabulary

```mermaid
flowchart TD
    D["Submission corpus"] --> C["Content Understanding and Markdown"]
    C --> P["Evidence-backed concept proposals"]
    F["Fabric sources and semantic models"] --> A["Ontology Agent or metadata export"]
    A --> T["Fabric TTL and binding snapshot"]
    T --> R["Reconciliation and conflicts"]
    P --> R
    R --> S["Steward review"]
    S --> V["Versioned ontology release"]
    V --> E["Extraction contract and shapes"]
    V --> X["Fabric-compatible projection"]
```

The corpus path asks **what business concepts this material uses**. The Fabric path asks **what the organization already models and stores**. They overlap, but neither is sufficient alone. A document may introduce an endorsement absent from a current semantic model. A column called `Limit` may describe credit, insurance, or a technical threshold; its name alone cannot establish its meaning.

Proposals retain original IRIs, definitions, source locations, and provenance. Names are comparison hints, not identity. Identical local names under different namespaces must not collapse merely because the strings match. Similarity can produce a review suggestion; it cannot authorize an equivalence assertion.

A steward decides whether a candidate is an existing concept, synonym, specialization, related concept, or conflict. A release is pinned by digest. Review must apply to the exact proposal being released; editing a proposal invalidates its earlier approval. Changes to values use fact correction. Changes to the meaning of properties use ontology review.

Fabric ontology import/export is a **preview interchange subset**. Import targets an empty item. The native item does not preserve an arbitrary OWL file unchanged. Keep the original TTL, import report, exported round trip, and semantic loss report. A successful import is not proof that every source restriction survived. See [Fabric import/export](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-import-export).

## 3. Document ingestion and grounded extraction

```mermaid
flowchart TD
    U["Submission bytes"] --> B["Raw artifact store"]
    B --> CU["Content Understanding analyzer"]
    CU --> M["Result JSON and Markdown"]
    O["Approved ontology and profile"] --> J["JSON Schema and rules"]
    M --> L["Azure OpenAI extraction"]
    J --> L
    L --> Q["Evidence and schema validation"]
    Q --> G["Fact review and commit"]
    G --> SQL["Bitemporal facts and outbox"]
    SQL --> RDF["Knowledge graph projection"]
    SQL --> FAB["Fabric data projection"]
```

**Analyzer configuration is application code.** Creating an analyzer inside an existing Content Understanding resource differs from provisioning that resource, its network, or Fabric capacity. The repository supplies analyzer configuration and gateway publication for existing Azure resources. [APIM publication](APIM_DEPLOYMENT.md)

Content Understanding provides layout-aware content. Preserve its complete result and the exact Markdown sent to extraction. The LLM receives the approved contract and bounded chunks of that Markdown. The ontology defines allowed predicates and types; the extraction profile supplies instructions, evidence requirements, and operational cardinality. Unsupported schema features must produce an explicit error or reported omission, never a silent reinterpretation.

The validation boundary checks predicates, value types, qualifiers, source identity, evidence, and business rules. Model confidence is a review signal, not proof. Missing fields should remain missing. Repeated mentions require reconciliation. Each-occurrence and aggregate limits are distinct slots, even when their values match. The supplied executable profile supports one policy and one coverage per submission; repeated schedules or multiple policies require an explicit profile/identity extension.

The structured-data path uses the same approved field mapping and SHACL checks. `Pipeline.stage_fabric` creates a separately reviewable candidate from the scoped Fabric snapshot. Approval can add corroborating evidence for an identical slot/value/valid interval. A disagreement is preserved for review rather than silently overwriting the document observation. The chatbot can also show the original snapshot alongside canonical facts, with its capture time and source identity.

The two-stage design costs an additional inference call compared with native Content Understanding field extraction. We choose it because the requested architecture needs reusable Markdown and explicit ontology grounding. A stable document family with a fixed field schema can be cheaper with a custom analyzer alone. Downstream validation and fact history still apply.

The current GA Content Understanding API is `2025-11-01`; Azure OpenAI uses `/openai/v1/`. Structured output support depends on the configured model deployment. See [analyzer configuration](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/concepts/analyzer-reference), [OpenAI API lifecycle](https://learn.microsoft.com/en-us/azure/foundry/openai/api-version-lifecycle), and [structured outputs](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs).

## 4. Storage responsibilities

| Layer | Contents | Purpose |
| --- | --- | --- |
| Blob Storage or ADLS | Raw document, analyzer result, Markdown, extraction output | Reprocessing and evidence audit |
| Azure HorizonDB for PostgreSQL | Slots, fact versions, commands, outbox and derived graph generations | Atomic correction, concurrency control and traceable graph queries |
| OneLake `Files` | Published raw/extracted/graph artifacts and snapshots | Fabric-accessible landing zone |
| Fabric managed tables | Curated field and graph projections loaded by the existing ingestion process | Analytics and ontology bindings |
| RDF export | Approved instance graph and provenance | Portable, reproducible point-in-time graph |
| Git | Code, ontology definitions, mapping changes, decisions, tests | Reviewable semantic and implementation history |

Uploading JSON to OneLake `Files` does **not** create a Delta table. Writing TTL does **not** materialize a Fabric graph. Run the explicit table-loading step and bind eligible entity/relationship tables. [OneLake access](https://learn.microsoft.com/en-us/fabric/onelake/onelake-access-api) and [ontology data binding](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-bind-data) describe these separate surfaces.

The Azure deployment targets the HorizonDB primary endpoint on PostgreSQL 17. Approval, outbox dispatch and strict graph reads use that endpoint so freshness checks see committed revisions. The offline demo uses SQLite. Disposable PostgreSQL exercises the SQL transactions and graph queries. The tenant rehearsal adds private connectivity, database identity and failover checks. [Database migration](HORIZONDB_MIGRATION.md) · [Recorded local test](../verification/GRAPH_PROJECTION_RESULTS.md) · [Live acceptance](LIVE_ACCEPTANCE.md)

## 5. FactSlot and bitemporal behavior

A FactSlot identifies a question about an entity: “What is this coverage's each-occurrence limit in USD?” Its identity includes tenant/knowledge/submission scope, subject, predicate IRI, and normalized qualifiers. The answer changes; the slot remains stable. Relationship slots include explicit object identity. This implementation records ontology version on fact versions and the bundle digest in extraction/review records; it does not put a release number into the slot key. A breaking change to predicate meaning therefore requires an explicit migration or new predicate IRI, not a silent definition edit.

For each answer, keep two independent half-open intervals:

- **Valid time:** when the answer applies in the business world.
- **Recorded time:** when this system believed that version.

Conceptual correction scenario derived from the one sample submission:

| Recorded on | Business interval | Answer |
| --- | --- | --- |
| January 10 | January 1 through December 31 | USD 2 million |
| March 10 | February 1 through February 28 | Corrected to USD 3 million |

The original version remains visible when asking what was known on February 15. At a knowledge time after March 10, the current view splits into an unchanged January segment, the corrected February segment, and the unchanged later segment. Half-open intervals `[start, end)` assign an exact boundary to one adjacent interval.

The PostgreSQL application explicitly implements valid and recorded intervals and commits each correction with its outbox event atomically. Database history alone does not infer business-effective dates. The scoped transaction protocol and temporal projection are specified in [the graph design](graph/GRAPH_PROJECTION_DESIGN.md).

## 6. Knowledge graph construction

The current PostgreSQL graph design, schema, consistency protocol, security boundaries and scaling plan are specified in [the detailed graph architecture](graph/GRAPH_PROJECTION_DESIGN.md). The CLI and Service Bus worker can rebuild a scoped generation. HTTP and MCP clients can read snapshots and outgoing neighborhoods. Chat requests can include a graph query to add evidence from that same generation at the requested dates. See the [walkthrough](WALKTHROUGH.md).

The graph projects **approved, time-filtered facts**. A business entity becomes an IRI; an object property becomes an edge; a datatype property becomes a typed literal. Assertion resources carry provenance, ontology release, slot/version identity, and time information. Conflicting versions are not flattened into an unexplained current triple.

SQL remains authoritative for commit history. Graph snapshots are rebuildable, and consumers must know their valid-as-of and known-as-of coordinates. Replaying an event must not duplicate facts. A failed projection can be rebuilt without rerunning the extraction model.

Fabric ontology and Fabric graph are distinct. An ontology can query bindings without graph materialization. Materialization is optional and has eligibility constraints; enable it where traversal adds value. See [materializing an ontology graph](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-graph).

## 7. Chatbot, MCP, and evidence lanes

```mermaid
flowchart TD
    C["Chat UI or MCP client"] --> A["Authenticated application"]
    A --> P["Ontology and query context"]
    P --> K["Approved canonical facts"]
    P --> G["Optional PostgreSQL graph neighborhood"]
    G --> E
    P --> F["Fabric data and ontology MCP"]
    P --> W["Work IQ delegated retrieval"]
    P --> I["Web IQ public evidence"]
    K --> E["Evidence bundle and source status"]
    F --> E
    W --> E
    I --> E
    E --> L["Grounded answer with citations"]
    L --> R["Feedback review queue"]
    R --> D["Approved fact or ontology change"]
```

The chatbot should display which sources were actually queried, which were unavailable, its ontology release, and the time coordinates. Unconfigured services and synthetic fixtures must not appear as live connections. A partial answer should be labeled partial and retain available citations.

The ontology is the shared semantic contract for document facts and mapped Fabric data. Work IQ and Web IQ contribute evidence. This does **not** imply that their entire contents have been converted into our ontology. Internal source material needs explicit mapping, validation, review, and canonical commit before it becomes a graph fact. Web IQ result text remains transient and is not enrolled into a permanent graph or derivative content dataset; see [its usage boundaries](https://learn.microsoft.com/en-us/web-iq/resources/faq).

| Surface | Role | Identity and boundary |
| --- | --- | --- |
| Fabric ontology MCP | A particular ontology and its grounded data | Preview; service-principal access currently unsupported |
| Fabric IQ MCP | Power BI reports/semantic models and DAX | GA, delegated only; no ontology/data-agent tools currently |
| Work IQ MCP | User-permitted Microsoft 365 and connected content | Delegated; `retrieve` is preview; discover its schema at runtime |
| Web IQ | Current public web evidence | Separate Microsoft service; Entra app-only production authentication |

References: [ontology MCP](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-mcp-server), [Fabric IQ MCP](https://learn.microsoft.com/en-us/fabric/iq/connectors/fabric-iq-mcp), [Work IQ retrieval](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/mcp/retrieve), [Web IQ quickstart](https://learn.microsoft.com/en-us/web-iq/get-started/quickstart). Checked November 21, 2026; tenant availability still requires a live check.

## 8. Feedback is a proposal

Feedback links to the answer, evidence IDs, ontology release, actor, and timestamps. Review classifies it as an unsupported answer, missing evidence, wrong entity, incorrect fact, source disagreement, or ontology gap. Each category follows its own correction path.

A fact correction needs a replacement value, valid interval, evidence, and authorized reviewer. An ontology correction needs proposal and release review. A thumbs-down cannot authorize either. Storing feedback does not imply retraining or fine-tuning. First fix the mapping, retrieval, contract, or prompt, then evaluate the change using the same submission.

## 9. Security, reliability, and observability

Request identity determines tenant and allowed scope. Body parameters cannot grant access. Hosted applications validate issuer, audience, signature, expiry, and roles. Downstream Work IQ/Fabric calls need separately acquired delegated tokens; never forward a token blindly to another audience. See [Entra OBO](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-on-behalf-of-flow) and [MCP security](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices).

The workflow assumes at-least-once delivery. Each side effect needs an idempotency key; canonical commits need durable outbox events. Complete a queue message after durable work succeeds. Bound retries and route permanent failures for repair. Existing Service Bus resources are used, not created.

The application instruments staging, review, correction, graph projection, chat and feedback with stage names and error classes. OpenTelemetry spans carry timing when a tracing provider is active. Azure Monitor export requires a configured connection string and exporter. The operator verifies actual delivery, correlation, redaction and alerts in the tenant. [Telemetry implementation](../src/ontology_fusion/telemetry.py) · [Operational evidence](PRODUCTION_HARDENING.md)

## 10. Where evaluation runs

The offline runner exercises deterministic cases on the synthetic application path. The gateway-quality runner exercises the public REST API with a scoped reader and independently reviewed expectations. Its results sit alongside the human security review, which checks tenant authorization, side effects and operational evidence at REST and MCP boundaries. Record the revision, ontology digest, dataset version and UTC run time so each observation can be tied to the release decision. [Evaluation workflow](evals/API_EVALUATION.md) · [Human review](evals/RED_TEAM_CASES.md)

## 11. What the demonstration proves

One sample submission can prove the application flow, contract validation, graph projection, temporal correction, and feedback routing reproducibly. It cannot establish extraction accuracy across document families, tenant authorization, live API compatibility, or scale. Fault and time variations of that same submission are regression tests, not a representative insurance corpus.

Accept a release in three stages: offline execution, adapter contract checks, and tenant-backed live acceptance. Keep the results separate. See [capabilities](CAPABILITIES.md), [live acceptance](LIVE_ACCEPTANCE.md), and [decisions](DECISIONS.md).

## Submission review and assessment records

Azure Blob Storage holds source candidates, steward-approved guideline editions, workflow events and reviewer attestations under tenant and knowledge-base keys. Submission artifacts add the submission ID. The workflow uses immutable numbered transitions and command bindings. Completion verifies a separate fact approval and its commit receipt. The canonical facts and their revisions remain in HorizonDB. [Review workflow](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision)

A partial document reader can verify a single original citation. Aggregate evidence products require an explicit submission grant and access to every listed source when the operator enables the document policy. The agent and REST API evaluate the caller's current grants before using retained artifacts. [Authorization and revocation](DOCUMENT_VISIBILITY.md)

An approved withdrawal closes the targeted version on the recording clock. Any surviving business-time slices retain their lineage. The same database transaction writes the command receipt and the outbox event. The worker rebuilds the projection from the approved history. A previously attested assessment can still be verified against the facts and rule available at its recorded cutoff.
