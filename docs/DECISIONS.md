# Architecture decisions and alternatives

These decisions describe this repository, not universal rules for all ontology projects. Each choice has a cost. Revisit it when the workload, tenant capabilities, or evidence changes.

## ADR 001 — Keep ontology definitions separate from facts

**Decision:** Version the ontology and extraction profile separately from source artifacts and bitemporal fact versions. Pin a digest in every run.

**Reason:** The statement “a coverage can have a limit” and the observation “this limit is two million” change for different reasons and require different review. Mixing them lets ordinary data updates accidentally redefine business meaning.

**Alternative:** A single graph containing schema and facts can be convenient for exploration. It still needs named contexts, permissions, and independent release controls. The physical serialization can be shared; governance cannot be collapsed.

## ADR 002 — Discover from both corpus and Fabric

**Decision:** Combine evidence-backed corpus proposals with Fabric TTL/metadata and preserve source identity. Reconciliation proposes changes for stewardship.

**Reason:** Documents expose business language absent from database schemas; structured data reveals established keys, relationships, and measures. Their disagreement is valuable information.

**Alternative:** Make Fabric the sole semantic master. This reduces reconciliation work when the enterprise vocabulary is already complete and centrally maintained. It is less suitable when new document concepts are a primary discovery requirement.

## ADR 003 — Master TTL plus supported platform projections

**Decision:** Keep portable ontology definitions, shape constraints, and source mappings under version control. Treat Fabric import/export as a supported subset with an explicit review/round-trip boundary.

**Reason:** [Fabric interchange](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-import-export) can transform or omit source semantics. A native item is not a byte-preserving ontology archive.

**Alternative:** Use a Fabric-native ontology as master. Prefer that when platform-specific capabilities matter more than portable semantics and the team accepts the supported subset.

## ADR 004 — Content Understanding first, LLM extraction second

**Decision:** Preserve Content Understanding result JSON and Markdown, then perform ontology-grounded structured extraction with Azure OpenAI.

**Reason:** The Markdown is reusable for discovery, extraction, evidence inspection, and retrieval. Schema compilation makes allowed fields explicit. It also gives a stable replay boundary when extraction prompts change.

**Cost:** Extra inference latency and billing. Content Understanding already supports native structured fields; use that simpler route when it meets the business contract. This implementation retains the requested two-stage flow.

References: [Content Understanding](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/overview), [structured output](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs).

## ADR 005 — Use a bounded extraction profile

**Decision:** The supplied profile models one policy and one coverage per submission, eight fields, three entity types, and two relationships. It is executable and reviewable rather than an implicit claim to handle arbitrary insurance packages.

**Reason:** Multi-policy bundles, repeated locations, schedules, and line items require explicit entity identity and cardinality design. Adding a list to the model output is insufficient if downstream slot construction still assumes one entity.

**Extension:** Introduce collection-aware profiles, entity keys, relationship evidence, per-item validation, and regression cases before accepting those documents. Do not silently flatten multiple coverages into one.

## ADR 006 — PostgreSQL authority; graph as projection

**Decision.** Azure HorizonDB for PostgreSQL is the production authority for canonical fact versions and the transactional outbox. The same database stores derived graph generations. The application uses psycopg and standard PostgreSQL tables and transactions. SQLite supports the offline demo, and disposable PostgreSQL supports SQL regression tests. [Migration and cutover](HORIZONDB_MIGRATION.md) · [Graph consistency protocol](adr/ADR-013-postgresql-graph-projections.md)

**Reason:** Review, interval splitting, concurrency, and outbox events need a clear atomic boundary. Rebuildable graph views avoid tying correctness to an eventually consistent export.

**Alternative:** A graph-primary store can simplify graph queries. It must still implement the same temporal and authorization guarantees. A managed graph service is not included merely to add another service to the architecture.

## ADR 007 — Explicit bitemporal semantics

**Decision:** Track business-valid and recorded intervals using half-open UTC boundaries and preserve superseded versions.

**Reason:** A later-known endorsement can alter an earlier business date. SQL system time alone cannot answer both dimensions. See [SQL temporal tables](https://learn.microsoft.com/en-us/sql/relational-databases/tables/temporal-tables).

**Alternative:** Event sourcing supports full replay but increases event-versioning and projection responsibilities. The version-table design is smaller for this scope.

## ADR 008 — Separate evidence retrieval from canonical ingestion

**Decision:** Chat can use local facts, Fabric, Work IQ, and Web IQ while identifying their source status and authority. External results do not automatically become canonical graph facts.

**Reason:** Retrieval is user- and time-dependent. A result may be useful context without being suitable permanent knowledge. Web IQ content additionally has usage/retention constraints; this project keeps its result text transient.

**Alternative:** Ingest all retrieved content into a shared index. That demands separate rights, ACL synchronization, retention, and semantic review; it is not the default here.

## ADR 009 — Respect delegated identity boundaries

**Decision:** Use app/workload identity for supported background Azure services, delegated identity for the current Fabric/Work IQ MCP paths, and audience-specific tokens.

**Reason:** Managed identity does not impersonate an employee. Current [Fabric IQ MCP](https://learn.microsoft.com/en-us/fabric/iq/connectors/fabric-iq-mcp) and [ontology MCP](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-mcp-server) have delegated-access constraints.

**Alternative:** A broad service account simplifies calls but changes the authorization meaning of every answer and weakens per-user trimming. It is not an acceptable transparent substitute.

## ADR 010 — Feedback requires a governed change

**Decision:** Save feedback with answer/evidence references. Fact corrections and ontology changes each require their appropriate authorized review.

**Reason:** The chatbot may misunderstand a user, and a user may be mistaken. A thumbs-down is useful evidence, not permission to rewrite history or schema.

**Alternative:** Automatic low-risk corrections can be added for rigorously defined cases, with evaluation and bounded authority. They must be explicit policy, not an accidental effect of a chat prompt.

## ADR 011 — One sample, multiple invariants

**Decision:** Use one synthetic submission and test its ingestion, correction, source joins, graph, historical answers, feedback, malformed variants, and provider failures.

**Reason:** This meets the requested sample constraint while checking meaningful failure boundaries. It does not provide corpus-wide accuracy evidence.

**Alternative:** A broader benchmark is needed before expanding extraction claims. Add one only when the user authorizes that scope.

## ADR 012 — Existing infrastructure only

**Decision:** Include application code, analyzer configuration, SQL application schema, runtime configuration, and CI. Exclude resource provisioning.

**Reason:** The user already has infrastructure. Application setup remains necessary to make the code executable.

**Consequence:** Capacity, networking, app registrations, role assignments, model deployments, data retention, and tenant preview enablement are environment prerequisites. The live acceptance record must identify which are actually verified.

## ADR 014 — Verify ontology changes inside the application

The release tooling uses the project's Python rules to compare two bundles and record the premises of each inferred RDFS statement. Verification checks each inference, reproduces the closure under the versioned rule table, and checks the evidence digest named by the steward. The Azure image and CI use this same implementation.

The producer and verifier share an application trust boundary. Reproducibility and tamper checks apply to the supported rule table. A review package from the previous engine requires a fresh comparison and steward decision before use in a new release. [Ontology change review](ONTOLOGY_CHANGE_REVIEW.md)

## ADR 015 — Publish the application through Azure API Management

REST is the primary contract for application operations. Generate the versioned gateway contract from FastAPI and check it in CI. Agent clients use a separate MCP transport and OAuth resource metadata route. APIM validates the incoming token and preserves it for the backend, which enforces the knowledge-base grant, roles and delegated retrieval. Private origin ingress and gateway routing are deployment prerequisites.

Workers, migrations and traffic promotion use operator identities. Ontology publication writes an immutable package, allowing a steward to approve a release independently of the operator promoting its revision. [API workflow](API_WORKFLOW.md) · [Gateway deployment](APIM_DEPLOYMENT.md)

## ADR 016 — Gate application changes through the client contract

1. Compare proposed REST operations with the accepted v1 contract and test the documented authorization boundary.
2. Exercise one labeled submission through the application HTTP interface and retain case-level evidence in CI.
3. Score a candidate deployment separately through APIM using approved synthetic cases and the release digest. An authorized human team reviews broader model behavior and tenant controls before rollout.

The evaluation runner is an operator tool. It calls the existing public operations, and its offline and tenant reports identify which environment was exercised. [Design procedure](API_DESIGN.md) · [Evaluation procedure](evals/API_EVALUATION.md)

## ADR 017 — Document grants for mixed submission results

Many approved facts, archived answers and graph edges combine evidence from several sources. The application requires an explicit submission grant and access to every listed document before returning these results or changing the submission. Only the pinned original-document citation reader can provide an excerpt to a reader with partial access. This keeps document provenance checks at the application boundary, including the path to cached results. The operator owns the trusted access policy across serving instances. [Document visibility](DOCUMENT_VISIBILITY.md)

## ADR 018 — Bind a review to an immutable candidate, rule and historical fact set

A submission review event carries the actor, role, prior version and exact candidate digest. Review completion links the independent canonical commit. A guideline attestation carries a separate authority, both query times, the rule and basis hashes, and the evidence returned at approval. Immutable archive writes make a retry recover the original record. The fact withdrawal itself belongs in the canonical transaction so the reviewed decision, closing interval and projection event succeed together.

The fixed stages and one GL rule keep the review path inspectable through APIM. Teams can supply a formally approved USD threshold and its applicability interval. Introducing another rule family requires a versioned evaluator and replay fixtures. [Review procedure](API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision)
