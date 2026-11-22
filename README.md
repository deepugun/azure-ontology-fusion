# Azure Ontology Fusion

An executable Azure/Fabric application for **ontology-grounded document extraction, structured-data reconciliation, bitemporal facts, knowledge graphs, and a cited chatbot with reviewable feedback**.

The project assumes your Azure and Fabric infrastructure already exists. It includes application code, Content Understanding analyzer configuration, SQL application schema, a Fabric table-promotion notebook, API/UI/MCP surfaces, and tests. It contains no Bicep or Terraform resource deployment.

Start with the local one-submission demonstration. Cloud adapters are separate, explicit integrations; local and mocked tests do not establish that your tenant's services are configured or live-verified. See [capabilities](docs/CAPABILITIES.md) and [live acceptance](docs/LIVE_ACCEPTANCE.md).

## PostgreSQL graph projection design and implementation

The live canonical store is **PostgreSQL only**. This release adds persistent, assertion-centric graph generations in that same database, with canonical foreign keys, bitemporal snapshots, strict freshness checks, atomic activation and bounded business traversal.

- [Deep technical design](docs/graph/GRAPH_PROJECTION_DESIGN.md): authority, schema, time, identity, ontology evolution, consistency, security, recovery and scaling tradeoffs.
- [Two-page technical architecture](docs/graph/graph-projection-architecture.pdf) and [editable vector diagram](docs/graph/graph-projection-architecture.svg).
- [Executable operations guide](docs/graph/OPERATIONS.md), [feature specification](docs/features/f013-postgresql-graph-projection.md), and [90-minute skilling lab](skilling/21-postgresql-graph-projections/README.md).
- [Actual verification results](verification/GRAPH_PROJECTION_RESULTS.md), including real local PostgreSQL and the same single submission.

With `FUSION_TEST_POSTGRES_DSN` pointing to an explicitly disposable PostgreSQL database:

```bash
python scripts/demo_postgres_graph.py --acknowledge-test-database --output .local/postgres-graph-demo
python -m pytest -q tests/test_postgres_graph.py
```

The rehearsal uses fixture extraction and Fabric data, but real PostgreSQL canonical commits and graph queries. New graph API/MCP/chatbot routing, relationship retraction and cross-submission identity projection remain explicit follow-on work. The existing chatbot continues to read canonical facts.

## What the complete flow does

```mermaid
flowchart TD
    D["Submission document"] --> CU["Content Understanding"]
    CU --> M["Preserved Markdown and result"]
    M --> L["Ontology-grounded extraction"]
    O["Reviewed ontology and profile"] --> L
    F["Mapped Fabric data"] --> V["Validated candidates"]
    L --> V
    V --> R["Digest-bound review"]
    R --> T["Bitemporal facts and outbox"]
    T --> G["RDF graph and Fabric tables"]
    T --> C["Cited chatbot and MCP"]
    IQ["Fabric, Work IQ, Web IQ"] --> C
    C --> FB["Feedback review"]
    FB --> R
```

There are also **two ontology discovery inputs**: concepts proposed from document Markdown and definitions exported from Fabric. Reconciliation preserves full IRIs and flags conflicts. An ontology steward approves the exact vocabulary/profile bundle before it becomes an executable release. Ordinary field corrections create new fact versions, not new ontology definitions.

## Run locally in a few minutes

Use Python **3.12 or later**, from this repository's root. No Azure credentials are needed for the local mode.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m pytest -q

ontology-fusion demo --output .local/demo
ontology-fusion --data .local/demo serve --port 8000
```

On Windows PowerShell, activate the environment with `.venv\Scripts\Activate.ps1` instead. Open [the local chatbot](http://127.0.0.1:8000) and [the API explorer](http://127.0.0.1:8000/docs).

The locked install includes Azure SDKs for offline adapter tests; it does not call Azure or require credentials. The lockfile pins transitive dependencies and verifies package hashes. `python scripts/verify.py --output .local/verification` runs the complete local gate, including all tests, a wheel build, and the one-submission rehearsal.

**CLI option placement matters:** global options such as `--project`, `--data`, and `--live` go **before** the subcommand. For example, use `ontology-fusion --data .local/demo serve`, not `ontology-fusion serve --data .local/demo`.

The local service binds to loopback and uses a clearly identified synthetic principal. Its deterministic parser/model fixtures let you inspect and test the complete application flow without cloud calls. It must not be exposed as a production unauthenticated service.

### What to inspect

The demo writes a report, ontology release, chat results, scoped source/field/review artifacts, the local fact database, and graph exports under the selected output directory. Its report includes `sample_count: 1` and `live_services_called: false`.

The single synthetic submission contains an initial USD 2 million each-occurrence limit and an endorsement raising it to USD 3 million effective July 1, 2026. The walkthrough records an initial observation, corroborating Fabric evidence, and a later-reviewed correction. Compare:

| Business date | Knowledge date | Expected approved limit |
| --- | --- | --- |
| August 1, 2026 | November 10, 2026 | USD 2 million, before the correction was recorded |
| August 1, 2026 | November 20, 2026 | USD 3 million, after the correction was recorded |
| March 1, 2026 | November 20, 2026 | USD 2 million, before the endorsement became effective |

The demo deliberately exercises an incomplete first-pass belief followed by a source-backed correction. It is not an extraction-accuracy benchmark. The Fabric row and service-response fixtures are representations of the same sample submission, not extra documents.

Use a fresh output directory for a new rehearsal. A completed demo report can be reused on a repeated invocation; report reuse is not a new live run.

## Where the ontology is

| File or layer | Meaning |
| --- | --- |
| [`ontology/baseline/ontology.ttl`](ontology/baseline/ontology.ttl) | Classes, datatype properties, object properties, definitions |
| [`ontology/baseline/profile.json`](ontology/baseline/profile.json) | Reviewed mapping from ontology predicates to extraction fields and qualifiers |
| [`ontology/baseline/fabric-bindings.json`](ontology/baseline/fabric-bindings.json) | Reviewed structured-source column mappings |
| `ontology.py` | Profile/ontology checks and generation of JSON Schema and SHACL |
| Candidate fields and fact versions | Instance data, separate from ontology definitions |
| RDF graph projection | Approved facts instantiated using ontology predicates, with provenance/time |

The supplied profile is deliberately bounded: **one policy and one coverage per submission, eight fields, three entity types, and two relationships**. Multi-policy packages, repeated schedules, fuzzy cross-document identity resolution, and arbitrary OWL-to-JSON compilation require explicit extensions. Do not silently flatten those cases into this profile.

Generate and inspect the executable contracts:

```bash
ontology-fusion validate --ontology ontology/baseline --output .local/contracts
ontology-fusion reconcile \
  --corpus examples/submission/corpus-ontology.ttl \
  --fabric examples/submission/fabric-ontology.ttl \
  --output .local/reconciliation
```

The baseline and demo approvals are synthetic teaching fixtures. Use the authenticated stewardship/release path for a real governed release. Review vocabulary and profile together; changing a JSON field without checking its ontology meaning is not sufficient.

## Chatbot and Microsoft IQ sources

The chatbot exposes ontology context, selected business/knowledge times, evidence citations, and source availability. It combines:

- **Document facts:** approved, bitemporal canonical knowledge.
- **Fabric data:** mapped snapshots and separately reviewed structured candidates; optional delegated ontology retrieval.
- **Work IQ:** current user-permitted organizational context.
- **Web IQ:** current public-web evidence from an explicit public query.

The UI must show unavailable or unconfigured sources honestly. Current external results do not become historical merely because the local query has an older `known_at` date. External retrieval does not automatically populate the permanent graph. Web IQ result text remains transient; the answer audit stores hashes/references rather than building a copied web-content dataset.

Fabric has two distinct MCP surfaces: the ontology-item endpoint is preview, while the GA Fabric IQ endpoint serves Power BI reports/semantic models and read-only DAX. The latter currently does not expose ontology/data-agent tools. Work IQ retrieval is also preview. Current delegated-authentication constraints are documented in [the architecture](docs/ARCHITECTURE.md).

### MCP server

Start the local Streamable HTTP server against the same demo data:

```bash
ontology-fusion-mcp --data .local/demo --transport streamable-http --port 8001
```

Connect your MCP client to `http://127.0.0.1:8001/mcp`. The available application tools are:

| Tool | Purpose |
| --- | --- |
| `get_ontology` | Read the approved version, field meanings, and relationships |
| `query_facts` | Read facts at both valid and knowledge times |
| `ask_knowledge` | Ask a cited question using explicitly selected sources |
| `submit_feedback` | Create an answer-linked review item |

The default MCP CLI transport is stdio; use it for clients that launch a local process. Azure mode requires authenticated Streamable HTTP. MCP SDK **1.29** is pinned; do not mix its API with upstream v2 examples without a tested migration.

## Use the existing Azure environment

Install cloud dependencies:

```bash
python -m pip install -e '.[azure,postgres,test]'
ontology-fusion doctor
```

Use [`.env.example`](.env.example) as the configuration inventory. **The application reads the process environment; it does not automatically load `.env`.** Populate your shell or host configuration deliberately, and keep short-lived tokens and secrets out of source control.

The credential mode is explicit:

| Mode | Usage |
| --- | --- |
| Local replay, default | No cloud calls; deterministic fixture providers |
| `--live` with `FUSION_CREDENTIAL_MODE=developer` | Azure CLI identity in the configured tenant for local Azure development |
| `--live` with managed mode | Managed identity on the existing Azure host |

For live API/CLI operations, configure Entra token validation and knowledge-base grants. Application roles separate `Knowledge.Read`, `Knowledge.Ingest`, `Fact.Approver`, and `Ontology.Steward`. The CLI uses a valid API-audience bearer token to establish the acting user's permissions. Downstream Work IQ/Fabric calls use a separately acquired delegated token through OBO, not blind token forwarding.

Apply [`sql/002_postgresql_canonical_facts.sql`](sql/002_postgresql_canonical_facts.sql) and, for persistent graph queries, [`sql/004_postgresql_graph_projection.sql`](sql/004_postgresql_graph_projection.sql) to the existing PostgreSQL database through your application-schema process. Configure a reviewed ontology release, storage, Content Understanding and model deployment. ODBC Driver 18 is needed only for the optional Fabric SQL source reader; PostgreSQL uses psycopg. Optional services include OneLake, Fabric SQL, IQ sources, Service Bus and Azure Monitor. The source view contract is in `integrations/fabric_sql.py`.

Use the command help and [live acceptance](docs/LIVE_ACCEPTANCE.md) for the real single-submission run:

```bash
ontology-fusion --live create-analyzer --help
ontology-fusion --live ingest --help
ontology-fusion --live fabric-read --help
ontology-fusion --live approve --help
ontology-fusion --live correct --help
ontology-fusion --live discover --help
ontology-fusion --live release --help
ontology-fusion --live dispatch --help
ontology-fusion --live worker-once --help
```

`create-analyzer` configures an application analyzer inside an existing service. It does not create the Azure resource. `ingest` preserves evidence and stages a candidate; `approve` requires the exact digest. `correct` stages a new reviewed version. `dispatch` and `worker-once` publish/process graph-projection events through an existing queue.

## Fabric tables and graph handoff

[`notebooks/promote_to_delta.py`](notebooks/promote_to_delta.py) validates a staged run and emits six scoped table datasets. Its pure Python path is locally testable; its Spark path merges them into an existing attached Lakehouse.

```bash
python notebooks/promote_to_delta.py --help
```

OneLake `Files` upload, Delta table promotion, ontology binding, and Fabric graph materialization are separate steps. The notebook does not create an ontology or native Graph item. For historical graph tables, select a projection and apply both valid/recorded-time constraints; an unfiltered history graph is not the current business state. Follow [FABRIC_HANDOFF.md](docs/FABRIC_HANDOFF.md).

## Tests and validation

**Latest executed result:** see [the graph release verification record](verification/GRAPH_PROJECTION_RESULTS.md) for the current clean-environment gate, real PostgreSQL tests and single-submission results. The earlier [122-test baseline record](verification/TEST_RESULTS.md) is retained as historical evidence; it does not validate later changes. Live Azure services and remote GitHub Actions have not been run.

```bash
python -m pytest -q
python -m ruff check src tests notebooks
python -m compileall -q src tests notebooks
```

Tests cover core grounding/review/temporal behavior, application/API/MCP paths, adapter contracts, outbox/worker failure behavior, and the pure Fabric transformation. Fault cases and temporal variants all derive from the one sample. Consult the delivered test report or CI result for the commands actually executed and their results. The GitHub Actions configuration repeats repository checks; a workflow file alone is not evidence of a successful remote run.

Live Content Understanding, Azure OpenAI, Azure PostgreSQL, Blob/OneLake, Fabric Spark/MCP, Work IQ, Web IQ, Service Bus, and Azure Monitor require separate tenant-backed acceptance. The code should be evaluated for your business workload before production deployment; one sample cannot establish broad accuracy, scale, or complete security assurance.

## Learn every component efficiently

The [`skilling/`](skilling/README.md) directory contains **18 technology modules**, each with its mechanism, code-reading route, design tradeoff, exercise, and primary references. Start with one submission, ontology, extraction, time, and chat; then study storage, identity, messaging, and operations.

- [Architecture and all flows](docs/ARCHITECTURE.md)
- [Why these choices and alternatives](docs/DECISIONS.md)
- [Operational walkthrough and recovery](docs/OPERATIONS.md)
- [Capabilities and limits](docs/CAPABILITIES.md)
- [Microsoft Learn and standards references](docs/REFERENCES.md)
- [Nebula comparison](docs/NEBULA_COMPARISON.md)
- [Future Dot maintenance through PRs](docs/DOT_MAINTENANCE.md)

The Nebula reference is [gajakannan/nebula-insurance-brain at d7e6c667](https://github.com/gajakannan/nebula-insurance-brain/tree/d7e6c667429387532b8abbc334385ff84a20aea0). This standalone implementation applies similar evidence, review, FactSlot, and temporal principles with Azure/Fabric integrations; it does not copy or claim to reproduce the entire upstream system. No recurring Dot automation is enabled.

### Competitive discovery upgrade (November 2026)

The new `ontology_fusion.discovery` module provides **review-only** corpus-wide ontology proposals and additive schema extension suggestions. It is inspired by FalkorDB's ontology-discovery lifecycle but runs on the existing Microsoft Foundry adapter. It does not deploy FalkorDB or mutate approved ontology releases. See [competitive onboarding](docs/COMPETITIVE_ONBOARDING.md) and [skilling module 18](skilling/18-competitive-ontology-discovery/README.md). Run the offline tests with `python -m pytest tests/test_discovery.py -q`.


## Feature specifications and governance

- [Feature catalog and per-feature specs](docs/FEATURE_CATALOG.md)
- [Governance, review authority and change paths](docs/GOVERNANCE.md)
- [Architecture decision matrix](docs/ARCHITECTURE_DECISION_MATRIX.md)
- [End-to-end execution and operations](docs/EXECUTION_FLOW_AND_OPERATIONS.md)

These documents describe both implemented behavior and planned acceptance gates; use `docs/CAPABILITIES.md` for actual verification status.

## Phase 1 research implementation

[Bounded iterative extraction and review-only entity resolution](docs/PHASE1_EXTRACTION_ENTITY_RESOLUTION.md) adds opt-in recovery (`Pipeline(..., recovery_passes=1)`) and deterministic identity proposals. It does **not** automatically merge entities or claim live Azure verification.

## Identity-review registry (local reference)

The new [`docs/IDENTITY_REGISTRY.md`](docs/IDENTITY_REGISTRY.md) documents an optional SQLite-backed, tenant-scoped review registry for Phase 1 entity-match proposals. It is **not yet integrated into the production API or canonical fact store**. Approvals and revocations are versioned and auditable; callers must enforce authentication and steward authorization.

## Production governance and AI assurance (local reference)

See [production hardening](docs/PRODUCTION_HARDENING.md) and [red-team cases](docs/evals/RED_TEAM_CASES.md). New modules `governance.py` and `evaluation.py` implement a local audit/lineage reference and deterministic evaluation gates. **These are not yet integrated into all application mutations or live Azure services.**

## PostgreSQL canonical store

See [PostgreSQL backend](docs/POSTGRESQL_BACKEND.md) for optional PostgreSQL support, migration, security limitations and live verification.


## PostgreSQL-only live backend
See [PostgreSQL architecture, schema, and deployment gates](docs/POSTGRESQL_ONLY.md). The live runtime rejects Azure SQL backend selection.
