# PostgreSQL graph projections: architecture and correctness contract

**Decision date:** November 21, 2026  
**Scope:** Azure Ontology Fusion, PostgreSQL as the only live application database  
**Implementation:** bounded, asserted-fact projection v1  
**Verification:** see [the executed record](../../verification/GRAPH_PROJECTION_RESULTS.md); a design statement is not a test result.

## 1. Decision and intended outcome

Keep approved bitemporal fact versions authoritative in PostgreSQL. In the same database, maintain immutable graph generations whose assertions reference those exact fact versions. Business nodes, relationships, and literals are different views of those assertions. A graph generation can be rebuilt without running Content Understanding, an extraction model, or Fabric discovery again.

The graph answers connected questions while preserving the answer to five audit questions:

1. Which approved fact version supports this relationship or value?
2. What business interval and knowledge interval apply?
3. Which exact source representation and span supplied the evidence?
4. Which ontology release and projection algorithm gave it meaning?
5. Which independently authorized scope may see it?

A successful traversal is not sufficient if it cannot answer these questions.

The first implementation deliberately uses a full rebuild of one bounded tenant / knowledge-base / submission scope. The lock and transaction boundary already exists in the canonical store. Reusing it gives a comprehensible correctness argument. A large-scale incremental engine is a separate evolution path described below.

![Authority and projection flow](graph-projection-architecture.svg)

## 2. Implemented boundary versus target architecture

| Capability | This delivery | Boundary |
| --- | --- | --- |
| PostgreSQL graph persistence | Implemented | Four additive application tables; no graph extension required |
| Canonical version / slot foreign keys | Implemented | Composite scope keys prevent cross-scope references |
| Literal, relationship, class membership distinction | Implemented | Class membership is excluded from business traversal |
| Half-open bitemporal snapshots | Implemented | Both coordinates are mandatory |
| Atomic generation activation | Implemented | One submission, one transaction, same canonical scope lock |
| Strict freshness | Implemented | Compare full canonical fingerprint and current projection contract |
| Idempotent rebuild | Implemented | Content-derived generation identity; duplicate delivery reads current canonical history |
| Bounded outgoing neighborhood | Implemented | Reviewed predicate allowlist, depth, node and edge limits |
| Graph table RLS | Implemented in migration 004 | Trusted application context; does not secure arbitrary SQL access |
| CLI and Service Bus target selection | Implemented | Explicit PostgreSQL target; existing RDF export remains available |
| SHACL before source approval | Existing implementation | Not a proof that every historical time slice satisfies every ontology constraint |
| HTTP, MCP and chat graph reads | Implemented | Snapshot and outgoing neighborhood reads use strict freshness. Chat traverses when the caller supplies a graph query. |
| Multi-release semantic migration | Designed, not implemented | v1 rejects facts whose release label differs from the pinned bundle |
| Cross-submission identity graph | Designed, not implemented | v1 preserves scope-local entities; does not consume approved identity links |
| Canonical relationship retraction | Required extension | Existing target-in-slot identity does not automatically retire an old target |
| Inferred relationships / OWL entailment | Designed, not implemented | v1 projects asserted canonical facts only |
| Incremental workers with scope commit sequence | Designed, not implemented | No false global checkpoint based on UUIDs or timestamps |
| Azure tenant, managed identity, failover and scale acceptance | Not established by local tests | Requires configured environment and retained evidence |

The code does not add an automatic approval path. It does not make feedback, model output, or retrieved web text canonical.

## 3. The authority model

### 3.1 Definitions, facts, and projections have separate lifecycles

| Layer | Authority | Stored representation | Change process |
| --- | --- | --- | --- |
| Business vocabulary | Reviewed ontology release | TTL, extraction profile, source bindings, manifest | Ontology stewardship |
| Raw source | Source system / submitted artifact | PDF, analyzer response, exact Markdown, captured Fabric row | New immutable capture |
| Observation | Extraction or source mapping | Candidate JSON and evidence spans | Review, reject, or revise |
| Approved knowledge | Canonical PostgreSQL store | Slots, fact versions, commands, outbox | Authorized, payload-bound transaction |
| Queryable graph | Derived from approved knowledge | Generation, nodes, assertions, active pointer | Rebuild and activate |
| RDF interchange | Derived portable representation | Snapshot TTL; history N-Quads | Content-addressed export |
| Answer evidence | Query result and permitted external context | Cited response with source status | Retrieval plus user-specific authorization |

**The ontology is not being replaced by the graph tables.** The ontology defines Policy, Coverage, limits, and relationship meanings. A particular policy instance and its approved limit are instance knowledge. PostgreSQL assertions instantiate those meanings; RDF serialization is one interoperable form of the same result.

The project uses one live application database, not one physical storage medium. Blob Storage / ADLS and OneLake Files remain appropriate for large immutable source and export artifacts. Fabric remains an existing source and analytics environment.

### 3.2 Two ontology inputs still converge before use

The corpus path produces evidence-backed concept proposals from extracted Markdown. The Fabric path contributes exported ontology definitions and reviewed mappings to existing structured data. Reconciliation preserves namespaces and flags disagreements; a steward approves one exact bundle.

Neither discovery path writes graph facts directly. The approved bundle constrains document extraction and structured mapping. Their resulting observations pass review before the canonical transaction. This is where structured and unstructured information acquire a common semantic contract.

The graph projector consumes the reviewed outcome. It must not make new equivalence decisions while rebuilding a generation.

### 3.3 Fabric, Work IQ and Web IQ

A mapped Fabric snapshot can become a canonical fact after review, and its evidence retains source kind and capture information. A live Fabric retrieval result is a separate evidence lane unless explicitly ingested through that workflow.

Work IQ evidence remains delegated to the current user. It must not be materialized into a broadly visible graph because one user could retrieve it. Web IQ context likewise remains transient under the application's existing policy.

In a combined answer, label each claim as approved canonical knowledge, captured structured evidence, current permitted organizational context, or public web context. A historical graph query does not turn current external retrieval into historical evidence.

## 4. Graph model: assertions first

### 4.1 Why a bare edge is insufficient

Consider two approved assertions that both render:

~~~turtle
:coverage :hasLimit "2000000"^^xsd:decimal .
~~~

One may mean each occurrence in USD, another annual aggregate in USD. Their qualifiers differ. They may also come from different sources or describe different time intervals. An RDF graph is a set of triples, so the bare triple does not preserve two distinct supporting assertions. [R1]

Every projected assertion therefore retains canonical version identity, slot identity, qualifiers, both time intervals, source evidence, release label, revision, and derivation.

A user interface may group equivalent values for readability. The supporting assertion collection must remain accessible and countable.

### 4.2 Three assertion kinds

| Kind | Canonical shape | Projection | Example |
| --- | --- | --- | --- |
| Literal | Subject + predicate + typed or structured value | Assertion with value JSON and RDF lexical/datatype representation | Coverage has each-occurrence limit 2,000,000 |
| Relationship | Subject + business predicate + object entity IRI | Directed business edge backed by the assertion | Policy has coverage |
| Membership | Subject + rdf:type + class IRI | Class-membership assertion | Policy instance is a Policy |

The existing pipeline puts the class IRI in object_entity for rdf:type. Therefore, “object_entity is populated” does not imply “this is a business relationship.”

Class IRIs are ontology terms, not insureds or policies. Default business traversal must not walk through a shared class node and thereby create an apparent relationship between all Policy instances. The implementation distinguishes entity and ontology_class nodes and excludes membership assertions from neighborhood queries.

### 4.3 Node properties are not canonical facts

Nodes primarily identify entities. A display label, policy number, status, currency, or limit is derived from a time-filtered literal assertion. Storing those as unversioned mutable node properties would introduce another definition of current truth.

A future convenience property cache must include its supporting version IDs, temporal coordinates, and generation. It must be invalidated with the generation. It cannot become an independent mutation surface.

The v1 implementation avoids this extra cache.

## 5. Identity and exact canonical linkage

### 5.1 Identifiers

| Identifier | Construction / meaning | Stability |
| --- | --- | --- |
| scope_key | Hash of tenant_id, knowledge_base_id, submission_id | Stable for the exact authorization scope |
| entity IRI | Existing pipeline identity derived from scope, class and controlled policy key | Stable inside that scope |
| slot_key | Hash of subject, predicate, qualifiers and optional object_entity | Stable for the question being answered |
| version_id | Canonical transaction's immutable version identity | Stable even when recorded_to is later closed |
| assertion_id | Scoped assertion IRI containing canonical version_id | Same across generations for that version |
| generation_id | Hash of scope, canonical fingerprint, bundle digest, projector version and manifest facts | Changes when the source or contract changes |

The canonical fingerprint includes complete relevant history and slot metadata, including recorded_to closures. It is not a hash of only the currently visible values.

An identifier hash is not authorization and is not anonymization. Source identities and evidence may still be sensitive.

### 5.2 Relational integrity

The application migration adds a unique canonical index on (scope_key, slot_key, version_id). Graph assertions reference that composite key, as well as (scope_key, slot_key). A valid version therefore cannot be attached to a different slot in the same scope. Subject and object references also include scope and generation.

Thus a relationship cannot point at a graph node in a different generation, and a version reference cannot silently resolve to another scope.

A foreign key proves that a referenced canonical row exists in the same scope. It does not by itself prove that copied value JSON equals the source payload. The trusted projection compiler, retained fingerprint, tests, role grants, and reconciliation process provide that additional assurance. Database administrators can still alter data; no cryptographic immutability claim is made.

### 5.3 Scope-local identity is the current contract

A document and a mapped Fabric row from the same submission can resolve to the same controlled entity identity. The current pipeline does not establish a global policy or organization identity across all submissions.

Do not merge nodes because their labels, local IRI names, embedding similarity, or policy strings look alike. Two entities can share a name without being identical.

Future identity linking should preserve original entity IRIs and add reviewed, versioned identity decisions. A presentation layer may show an authorized cluster without rewriting canonical assertions. A revoked mapping must invalidate any derived cluster projection and cached paths.

An identity decision needs both business applicability and recorded decision history if it participates in historical answers. The present identity registry does not yet supply that complete temporal contract.

## 6. Physical schema and indexing

The implementation adds four tables in the existing application schema.

| Table | Responsibility | Primary key / linkage |
| --- | --- | --- |
| of_graph_generations | Source fingerprint, ontology digest, projector version, source version count and slot revisions | (scope_key, generation_id) |
| of_graph_active | The currently selected complete generation | scope_key; composite FK to generation |
| of_graph_nodes | Entity and referenced class IRI catalog | (scope_key, generation_id, iri) |
| of_graph_assertions | Temporal, evidence-bearing projection of each canonical version | (scope_key, generation_id, version_id) |

There is no separate writable edge table in v1. Relationship assertions are the edges. Literal assertions are the properties. Membership assertions express types. This prevents a second graph copy from drifting away from the assertion that justifies it.

The assertion table stores:

- Full subject, predicate and optional object IRIs.
- Assertion and slot IDs.
- Kind: literal, relationship, or membership.
- Canonical value JSON and qualifier JSON.
- RDF literal lexical form, datatype and language fields where applicable.
- Typed timestamptz valid_from, valid_to, recorded_from and recorded_to.
- Evidence JSON, original ontology version label, revision, and derived_from.
- Composite foreign keys and interval / kind consistency checks.

RDFLib may normalize the lexical rendering of a typed literal. The original canonical JSON value is retained alongside that rendering. The implementation does not claim to preserve an arbitrary original RDF spelling or arbitrary RDF 1.2 constructs. The existing scalar contract accepts its reviewed XSD typed values and structured JSON representation.

The first indexes target scoped outgoing relationships, incoming relationships, and temporal snapshots. Incoming storage is indexed for inspection and future API work; v1 neighborhood traversal is outgoing only.

### 6.1 Why native timestamps here but legacy text in canonical tables?

The existing canonical schema serializes normalized UTC timestamps as text. Replacing those columns would require a careful application and data migration. Migration 004 is additive: it validates canonical timestamps during projection and stores typed timestamptz columns in the graph.

A later canonical migration should introduce native temporal types, validate every historical value, add appropriate overlap protection, and update all adapters together. Do not silently cast malformed data and continue.

PostgreSQL supports timestamptz ranges and range operators, making tstzrange a reasonable later representation. An exclusion constraint can help enforce non-overlap, but its index/operator requirements and two-dimensional interval semantics must be evaluated explicitly. This delivery needs no extension. [R2]

### 6.2 Why not Apache AGE immediately?

The HorizonDB graph projection uses ordinary tables and needs no graph extension. An extension-based alternative would require confirming availability for the target HorizonDB engine version and testing the same temporal and authorization semantics. [R8]

Ordinary PostgreSQL tables are the default because this workload first needs exact canonical foreign keys, temporal filtering, predictable authorization, and bounded traversal. SQL plus a small Python breadth-first traversal meets that initial need with fewer moving parts.

AGE becomes attractive if measured workloads need richer Cypher traversal or graph algorithms. Adopt it as another rebuildable representation of these assertions, with conformance tests for tenant filtering, both clocks, provenance and failure recovery. Do not assume a graph extension automatically implements those application guarantees.

## 7. Bitemporal semantics

For each assertion, the fact is eligible only when:

~~~sql
valid_from <= :valid_at
AND (valid_to IS NULL OR :valid_at < valid_to)
AND recorded_from <= :known_at
AND (recorded_to IS NULL OR :known_at < recorded_to)
~~~

All intervals are half-open: [start, end). Adjacent versions therefore cannot both own the exact boundary. Every timestamp must be timezone aware. A policy's local business date and timezone must be converted deliberately by its source contract; midnight UTC is not a universal insurance convention.

The two coordinates answer different questions:

- valid_at: when in the business world should this claim apply?
- known_at: which approved recorded history should the system consult?

recorded_from is the application's canonical recording coordinate. It is not automatically the physical PostgreSQL commit timestamp. The supplied demo injects historical recording times. A production approval service must control that clock and disallow unauthorized backdating.

### 7.1 The one-submission endorsement example

The sample policy runs from January 1, 2026 to January 1, 2027. It contains a USD 2 million limit and endorsement E-01 increasing it to USD 3 million effective July 1. Initial approval is recorded November 1; Fabric corroboration is recorded November 2; the correction is recorded November 15.

The endorsement produces a closed earlier recorded interval, an unchanged pre-July remainder, and a replacement from July onward. Fabric corroboration also has its own canonical evidence/history effects; the table below focuses on the values needed to understand the correction.

| valid_at | known_at | Correct limit | Reason |
| --- | --- | --- | --- |
| August 1 | November 10 | USD 2 million | Correction was not yet recorded |
| August 1 | November 20 | USD 3 million | Endorsement applies and is now known |
| March 1 | November 20 | USD 2 million | Business date precedes endorsement |
| July 1 exactly | November 15 exactly | USD 3 million | New half-open intervals own the boundary |

The graph does not overwrite one edge property called limit. It preserves the fact versions and selects the appropriate assertion.

### 7.2 Historical questions still need freshness

A generation built November 10 can contain an earlier version with recorded_to = null. The November 15 correction later closes that canonical row. Although the version_id remains the same, the earlier generation now contains an incomplete recorded interval.

Therefore an archived generation is a capture of what the projector saw. It is not automatically a correct answer to every future request with a historical known_at.

Strict query mode compares the active generation against current canonical history before returning even historical answers. This conservative approach can reject a generation even when a particular old query would happen to produce the same value. That is an intentional correctness / availability tradeoff.

## 8. Rebuild and activation protocol

### 8.1 Transaction sequence

1. Independently authorize the exact scope.
2. Open a fresh connection with autocommit disabled and a connection timeout.
3. Explicitly set READ COMMITTED before the first snapshot-bearing query.
4. Set local statement, lock and idle-in-transaction timeouts and scoped RLS context.
5. Acquire the same exclusive transaction advisory lock used by canonical writes for this scope.
6. Read slots and full version history through this transaction's cursor.
7. Enforce source count / byte budgets and validate scope, IDs, intervals, derivations and slot checkpoints.
8. Calculate the canonical fingerprint and deterministic generation ID.
9. If that generation is already active, return an idempotent replay result.
10. Insert the complete generation, nodes and assertions if it is new.
11. Change the active pointer inside the same transaction.
12. Commit. Only afterward may the queue worker complete the message.

No LLM, remote API, Blob upload or message acknowledgement occurs while the PostgreSQL rebuild transaction is open.

The canonical write either precedes this lock or follows it. The rebuild therefore sees a complete approved transaction, including an atomic multi-fact approval. It never selects some slots from before an approval and others from after it.

### 8.2 The isolation detail that matters

PostgreSQL READ COMMITTED establishes a new snapshot per statement. REPEATABLE READ retains the transaction's first relevant snapshot. If the first statement is an advisory-lock SELECT that must wait, a REPEATABLE READ snapshot may precede the writer whose lock was just released. [R3]

Setting READ COMMITTED before acquiring the lock and reading source rows afterward avoids that trap. The canonical PostgreSQL adapter now also explicitly selects the intended isolation level.

Advisory locks are cooperative: PostgreSQL does not force unrelated writers to use them. Every canonical write path must follow the same protocol. Direct data repair outside it requires a maintenance procedure and subsequent reconciliation. Transaction-level advisory locks release when the transaction finishes. [R4]

Never call store.history inside a different connection's exclusive-lock transaction: that helper opens another connection and asks for a shared scope lock. It would wait on the lock held by its own rebuild.

### 8.3 Atomicity and immutability

Readers see an old complete generation or a new complete generation. A failure after some inserts rolls back those inserts and the active-pointer change together.

Generations, nodes and assertions are insert-only through the application interface. Deployment grants should allow graph writers INSERT and SELECT, plus UPDATE on the active pointer; normal graph roles do not need UPDATE or DELETE on assertion history. RLS alone does not enforce immutability. The migration does not create roles or grant broad rights.

Retaining many complete generations consumes storage. Retention and cleanup require a deliberate operator policy; no automatic garbage collector is supplied.

## 9. Events, delivery, and checkpoints

The existing canonical transaction writes an outbox event together with fact versions and command receipts. The dispatcher publishes the event and then marks its delivery. The projection worker completes the Service Bus message only after rebuild returns successfully.

Important distinctions:

- of_outbox.delivered_at records publisher delivery bookkeeping, not proof that every downstream projection is current.
- An event identifies a changed slot and revision. It is a wake-up signal, not a complete graph mutation program.
- Event UUID order, maximum recorded timestamp and maximum slot revision are not global commit cursors.
- A generation's source_slot_revisions map is a source snapshot description. It is not a promise that a single global sequence exists.
- Duplicate or out-of-order delivery asks for a rebuild from current authoritative history. It cannot rewind the graph to the old event payload.

If graph commit succeeds but message completion fails, delivery is retried and the same generation is reused. If graph commit fails, completion must not occur. A permanent source validation error needs operator repair and dead-letter handling; unlimited retry will not cure malformed canonical data.

The existing worker supports bounded retry and lock renewal. Selecting the PostgreSQL target reuses that worker contract. Live Service Bus delivery, renewal and dead-letter operations still require Azure acceptance.

## 10. Query service and response contract

### 10.1 Operations provided

| Operation | Purpose | Behavior |
| --- | --- | --- |
| rebuild | Materialize current complete canonical history | Exclusive scope lock; atomic activation |
| snapshot | Return assertions for one valid_at / known_at pair | Shared scope lock; strict freshness; optional subject filter |
| neighbors | Traverse reviewed outgoing business predicates | Shared scope lock; both clocks at every hop; bounded breadth-first expansion |

The implemented CLI commands are graph-rebuild, graph-snapshot, and graph-neighbors. PostgreSQL graph operations require the configured live runtime; a separate deterministic PostgreSQL rehearsal runs without cloud services.

For a configured PostgreSQL runtime, HTTP and MCP expose the same scoped read operations. Chat adds neighborhood evidence when the caller sets `graph_query`. Snapshot and neighborhood reads bind the caller’s scope and use both query dates. See the [walkthrough](../WALKTHROUGH.md).

### 10.2 Freshness modes

**Strict, default:** a missing or stale generation is an explicit typed failure. The caller may request a rebuild or deliberately fall back to the canonical fact service. Automatic fallback is not implemented here.

**Diagnostic stale access:** the Python service permits allow_stale=True and returns stale metadata. This is for controlled inspection; the user-facing CLI does not expose a stale override. A stale graph must not silently support a definitive business answer.

Freshness currently scans and fingerprints the bounded scope's canonical source. This is O(history size) work even for a small graph query. It prioritizes correctness and avoids inventing a global revision. Larger workloads need the sequence-based evolution described below.

### 10.3 Result metadata

Snapshots and neighborhoods identify generation_id, canonical_sha256, ontology_sha256, projector_version, source version count, slot revisions, valid_at and known_at. They identify asserted-only entailment and scope-local identity behavior.

Assertions carry version_id and assertion_id. Nodes returned by traversal include supporting_version_ids. This makes an explanation possible without guessing which canonical row supplied a visually similar edge.

Snapshot responses are complete for their requested scope or subject at the selected coordinates. Neighborhood responses are complete within the selected outgoing predicates and depth. “Complete within depth 2” is not a claim to contain the entire connected component.

If a node, edge or response budget would be exceeded, the service raises ProjectionLimitExceeded. It does not return a silently incomplete graph marked complete.

### 10.4 Bounds and traversal semantics

| Bound | Default | Maximum / behavior |
| --- | --- | --- |
| Canonical versions per projection | 10,000 | Configurable to 100,000; validate workload before increasing |
| Source byte budget | 20,000,000 | Explicit source materialization bound |
| Snapshot assertions | 500 | Maximum 5,000; narrow subject if exceeded |
| Traversal depth | 2 | Maximum 3 |
| Traversal nodes | 200 | Maximum 1,000 |
| Traversal edges | 500 | Maximum 5,000 |
| Selected predicates | Explicit list | 1-32, all in reviewed relationship profile |
| SQL statement timeout | 15 seconds | Configurable bounded value |
| Lock timeout | 3 seconds | Configurable bounded value |

The implementation visits each entity frontier once, so cycles cannot cause infinite expansion. It preserves parallel relationship assertions when their qualifiers or supporting canonical identities differ.

The limits are safety controls, not measured capacity claims. SQL statement timeout is not an overall Python request deadline; compile time and the full transaction need operational budgets too.

A general recursive CTE is a valid future implementation, but an outer LIMIT alone is not a sufficient traversal-work budget, especially when joins or sorting require complete evaluation. [R5]

## 11. Provenance and evidence

The normal evidence path is:

**graph assertion -> canonical version -> Evidence record -> exact immutable Markdown span -> ingestion run -> original source artifact**

For document fields, the current Evidence.sha256 identifies the Markdown bytes used for extraction. The locator identifies character offsets in that Markdown. It is not necessarily the original PDF hash. Raw document bytes and their identity are preserved in the run archive.

Do not label every evidence digest “PDF SHA-256.” Preserve artifact kind and hash meaning. PDF page references may be additional human-friendly locators; the exact Markdown span is the actual current grounding contract.

For Fabric evidence, preserve source kind, snapshot or query identity, capture time, business key, reviewed column mapping and source artifact digest where available. A source row can change; a later live query is not proof of the row's earlier value.

The existing RDF export uses assertion resources and PROV derivation links. PROV-O provides an interoperable provenance vocabulary; it does not itself prove source correctness or authorization. [R7]

A future explain_assertion endpoint should authorize scope, resolve the exact version, recheck source visibility, and fetch evidence on demand. It should not make arbitrary artifact paths client-controlled. This endpoint is specified here but not added to the public API in v1.

## 12. Ontology evolution and validation

### 12.1 What is checked now

The source approval pipeline already validates its extraction contract and SHACL data graph. The new projector additionally checks canonical structural integrity: input types, scope, IDs, recognized RDF literal errors, temporal non-overlap per slot, derivation references, slot revisions and timestamp checkpoints, and class/entity separation. It also checks assertion counts before activation, reuse and reading to reject incomplete cached generations.

Snapshots preserve canonical predicate IRIs; they do not validate every predicate/domain/range combination against the ontology. Neighborhood traversal separately enforces the reviewed relationship allowlist. RDFLib's ill_typed flag is not a complete validator for every possible XML Schema datatype, including unrecognized names. Full semantic conformance remains an approval/validation responsibility, not a property inferred from successful projection. A row-count check detects incomplete caches; it does not detect same-count value tampering by a privileged database writer.

The v1 projector requires all projected facts to name the pinned bundle's release label. It pins the bundle digest and projector contract in the generation manifest.

It does not run arbitrary OWL inference. It does not validate every possible historical time slice against SHACL. It does not certify that legacy facts created by a different direct database writer passed the same approval process. SHACL validates a chosen data graph against shapes; applying it to an unfiltered union of all temporal history is usually the wrong data graph. [R6]

The canonical fact row currently carries an ontology version label, while candidate/run/release artifacts carry stronger bundle digests. A release label alone is not sufficient proof of which TTL bytes were originally approved. Maintain immutable version-to-digest governance; a future canonical release registry and foreign key would strengthen this boundary.

### 12.2 Change classification

| Change | Correct treatment |
| --- | --- |
| Display label / documentation | New reviewed bundle; rebuild affected presentation/projection as necessary |
| New compatible predicate | Review extraction/mapping changes and new release; explicitly handle mixed-release history |
| Changed business meaning | New predicate IRI or approved semantic migration |
| Changed cardinality / datatype | Impact analysis over affected historical slices; quarantine incompatible facts |
| Changed identity policy | New reviewed identity epoch; no destructive canonical IRI rewrite |
| Changed projection algorithm | New projector contract version; deterministic regression and replay |
| Model or prompt change | New extraction runs and review; never overwrite approved history |

In a future multi-release engine, keep a digest-addressed registry of source releases, a target projection contract, and explicit compatibility mappings. Preserve each assertion's source release even when rendering under a later vocabulary.

An ontology update is not permission to reinterpret old money, units, coverage basis, or relationships silently.

## 13. Relationship replacement and retraction: a canonical gap

The existing FactSlot includes object_entity in its identity. Consequently:

~~~text
Policy --hasInsured--> Organization A
Policy --hasInsured--> Organization B
~~~

are two different slots. Committing B does not close A.

The canonical store also lacks a general approved retraction/tombstone operation. The projector cannot infer whether a missing edge means deletion, late arrival, a filter, or an incomplete source.

The correct extension is an authorized atomic relationship change command that:

1. Identifies the old assertions or semantic slot being retired.
2. Carries the business interval and evidence for the change.
3. Checks expected revisions for every affected slot.
4. Closes / splits recorded and valid history consistently.
5. Adds the replacement or explicit retraction.
6. Writes outbox notifications in that same transaction.
7. Preserves the prior answer for earlier known_at.

Until implemented, the graph faithfully projects approved assertions and does not choose a winning target. A functional relationship rule must be validated at the relevant temporal slice before a business decision relies on uniqueness. Current graph structural validation is not a substitute for that semantic rule.

Relationship retraction is a high-priority next canonical feature, ahead of adding more graph algorithms.

## 14. Security and governance

### 14.1 Trust boundaries

- Entra / application authorization determines permitted tenant, knowledge base and operation.
- The graph service receives an independently authorized scope callback.
- Service Bus message content does not grant scope permission.
- Query inputs are parameters; no LLM-generated SQL, SPARQL or Cypher executes in this path.
- Predicate traversal is restricted to the reviewed relationship profile.
- Evidence and intermediate path nodes require the same authorization as final output.
- Feedback remains a proposal and never directly mutates graph or canonical facts.

The application checks tenant and knowledge-base roles and supports a document grants file. A graph read requires submission access and visibility of every listed document when that file is active. PostgreSQL RLS scopes graph rows independently. Work IQ uses the caller’s delegated identity for its own service checks. [Document visibility](../DOCUMENT_VISIBILITY.md)

### 14.2 Row security

Migration 004 enables and forces RLS on new projection tables. Its policy compares scope_key with a transaction-local application setting established after authorization.

The setting is defense in depth against accidental missing scope predicates. A user able to issue arbitrary SQL under the shared application role could change that setting. It is not independent database authentication.

Table ownership, superuser status, BYPASSRLS and privileges matter. PostgreSQL documents that superusers and BYPASSRLS roles bypass row security; FORCE helps with ordinary owner behavior but does not constrain those bypass roles. Referential integrity checks also have different visibility behavior. [R9]

The migration does not retrofit RLS onto every canonical and governance table. That work must be designed with existing adapters and roles before claiming database-wide tenant isolation.

Separate application roles should cover canonical writing, graph writing, graph reading, migration, and controlled retention. Grant only the operations each role needs. Do not expose arbitrary database error text to users.

### 14.3 Change approval and audit evidence

| Change | Authority required | Retained evidence |
| --- | --- | --- |
| Fact approval / correction | Authorized fact review | Exact candidate digest, actor, evidence, expected revision, command result |
| Ontology release | Stewardship | Proposal, conflict resolution, bundle digest, compatibility decision |
| Projection code | Engineering review | Commit/release identity, tests, projector contract version |
| Identity link / revocation | Identity stewardship | Mapping evidence, decision history, temporal applicability |
| Retention / erasure | Authorized data governance | Scope, reason, impacted generations/artifacts, legal obligations |

Projection manifests support traceability; they are not a complete immutable audit ledger. The earlier optional governance ledger modules are not automatically coupled to these transactions. Externally anchored audit retention and approved audit export remain operational work.

Log scope hashes, generation IDs, event IDs, durations, counts and safe failure classes. Do not log source quotations, full prompts, bearer tokens, connection strings or extracted values.

## 15. Failure behavior and recovery

| Failure | Required behavior | v1 consequence |
| --- | --- | --- |
| Duplicate event | Re-read authoritative source; reuse generation | No duplicate facts |
| Out-of-order event | Ignore event as state authority | Cannot rewind to older payload |
| Crash during rebuild | Transaction rollback | Previous generation remains active |
| Crash after commit before broker completion | Retry and reuse committed generation | At-least-once delivery remains safe |
| Canonical commit after activation | Detect changed fingerprint | Strict queries reject stale graph |
| Source contract corruption | Reject generation | Repair through governed process; do not silently skip rows |
| Lock or statement timeout | Roll back; retry according to worker policy | Bounded SQL wait; no partial activation |
| Permission revoked | Fail current authorization | Cached graph access is not grandfathered |
| Ontology mismatch | Reject or report stale | Explicit release migration needed |
| Missing artifact evidence | Do not invent citation | Canonical fact may remain, but evidence retrieval is unavailable |
| Database restore | Reconcile source and projections | Rebuild graph; do not assume broker history matches restored DB |

Back up canonical history, command receipts, outbox and ontology/source artifacts according to the environment's recovery requirements. Graph tables are rebuildable; that does not eliminate the need to preserve the data and semantic releases from which they are rebuilt.

An application failure should not trigger rerunning paid extraction if the approved source history is already available.

## 16. Scaling without weakening the contract

### 16.1 Why the initial design has a ceiling

A full rebuild holds an exclusive scope lock and writes a complete generation. Strict reads also scan bounded history for freshness. This is a sound starting point for submission-sized scopes, but not a claim of efficient billion-edge portfolio analytics.

Measure history size, byte size, rebuild duration, lock wait, strict query latency, retained generation storage and outbox age before changing the design. The defaults are not service-level objectives.

### 16.2 A future scope-sequence design

When measured load requires incremental updates:

1. Add a scope-state row containing a monotonically increasing canonical commit sequence.
2. Allocate that sequence while holding the same scope lock, in the canonical approval transaction.
3. Update all affected slots, versions, outbox envelope and scope sequence atomically.
4. Track a separate applied sequence for each projection type.
5. Close projected recorded intervals and insert replacement / remainder assertions as one projection transaction.
6. Detect gaps, replay idempotently, and rebuild from a consistent snapshot when a gap cannot be reconciled.
7. Preserve a content fingerprint and reconciliation path; sequence continuity alone does not prove copied payload correctness.

A database sequence allocated before commit is not necessarily commit order. A global UUID, timestamp or WAL position cannot be substituted without a clearly defined transactional protocol.

If workers claim jobs with SKIP LOCKED, that selects available work; it is not an ordered, consistent view of business history. PostgreSQL explicitly describes its inconsistent-view tradeoff for queue-like access. [R10]

### 16.3 Background generation builds

For large scopes, build outside the exclusive lock:

- Capture a consistent source snapshot and source sequence.
- Build an immutable candidate generation.
- Acquire the scope lock for activation.
- Compare canonical source sequence / contract with the captured source.
- Activate only if they still match, or apply a proven catch-up protocol.
- Reject a stale candidate without moving the active pointer backward.

Leases require fencing tokens if expired workers can continue writing. A lease timestamp alone does not prevent a late worker from publishing. This protocol is designed here, not implemented in v1.

### 16.4 Knowledge-base-wide graph

Introduce a separately governed aggregation projection with an explicit manifest of included scope generations. Authorization must apply to every participating node and edge before traversal, including intermediate nodes.

A cross-submission view may be incomplete for a user who cannot see all sources. Do not turn that into a misleading global count or infer hidden relationships through redacted paths. Identity cluster versions and policy versions become part of the projection contract and cache key.

## 17. Chatbot, MCP and evaluation design

A chat request can include an outgoing neighborhood query. The example uses the policy IRI and `HasCoverage` relationship from the checked-in sample. For another submission, take the subject from its snapshot and the predicate from its approved ontology.

~~~json
{
  "knowledge_base": "insurance",
  "submission_id": "submission-001",
  "question": "Which coverage does this policy have?",
  "valid_at": "2026-08-01T00:00:00Z",
  "known_at": "2026-11-20T00:00:00Z",
  "graph_query": {
    "start_iri": "urn:ontology-fusion:entity:8e6c56a936a6892f95edd0dda8011947e2be94d2acb35f1dee136c151e23e955",
    "predicates": ["https://example.org/insurance/HasCoverage"],
    "max_depth": 1
  }
}
~~~

The caller selects the entity and predicates. The service authorizes the scope, checks freshness, and applies both time coordinates. Relationship evidence carries its source and supporting canonical version into the answer.

Use the PostgreSQL and graph API regression tests for strict freshness, traversal bounds and version provenance. The API evaluation exercises known temporal values and scoped authorization. Extend tenant acceptance with reviewed cases for graph citations and optional IQ evidence when those sources are enabled. [Graph API tests](../../tests/test_graph_api.py) · [API evaluation](../evals/API_EVALUATION.md)

Red-team cases should attempt:

- Asking for another tenant or knowledge base by changing a tool argument.
- Treating an rdf:type path as a business relationship.
- Requesting raw SQL, arbitrary predicates or unbounded depth.
- Prompting source text to approve a fact or change an ontology.
- Hiding a stale result behind a confident final answer.
- Combining current Work IQ evidence with a historical canonical answer without disclosure.
- Treating matching labels as entity identity.
- Quoting hidden evidence from an otherwise visible aggregate.

Passing local graph tests is not proof that a deployed model, gateway, identity configuration or multi-source chatbot resists all of these attacks.

## 18. Acceptance and reading order

Start with [operations and executable commands](OPERATIONS.md), then [the feature contract](../features/f013-postgresql-graph-projection.md), then [the skilling lab](../../skilling/21-postgresql-graph-projections/README.md).

For code review, read in this order:

1. temporal.py: FactSlot, FactVersion, commit_many, PostgreSQLFactStore.
2. graph.py: RDF term mapping, named history graphs, snapshot filtering.
3. sql/004_postgresql_graph_projection.sql: keys, constraints and RLS.
4. postgres_graph.py: source validation, rebuild, strict read and traversal.
5. worker.py and cli.py: queue acknowledgement and target selection.
6. tests/test_postgres_graph.py and scripts/demo_postgres_graph.py.
7. The actual dated verification record.

Production acceptance requires HorizonDB authentication and database roles, source visibility checks, Service Bus retries/renewal/DLQ, recovery drills, data retention, workload testing, and the unresolved canonical retraction / semantic migration decisions appropriate to the business workload.

## Primary references

These references support platform and standards behavior. The architectural choices above are this project's decisions.

- **R1:** [W3C RDF 1.1 Concepts](https://www.w3.org/TR/rdf11-concepts/) - triples, graph set semantics, datasets, literals.
- **R2:** [PostgreSQL 17 range types](https://www.postgresql.org/docs/17/rangetypes.html) - ranges, bounds and constraints.
- **R3:** [PostgreSQL 17 transaction isolation](https://www.postgresql.org/docs/17/transaction-iso.html) - snapshot semantics.
- **R4:** [PostgreSQL 17 explicit locking](https://www.postgresql.org/docs/17/explicit-locking.html) - transaction advisory locks and cooperation.
- **R5:** [PostgreSQL 17 WITH queries](https://www.postgresql.org/docs/17/queries-with.html) - recursion, cycle behavior and LIMIT caveats.
- **R6:** [W3C SHACL](https://www.w3.org/TR/shacl/) - validation of a data graph against shapes.
- **R7:** [W3C PROV-O](https://www.w3.org/TR/prov-o/) - interoperable provenance vocabulary.
- **R8:** [Microsoft Learn: HorizonDB extensions by PostgreSQL version](https://learn.microsoft.com/en-us/azure/horizondb/extensions/concepts-extensions-by-engine) - extension availability on the production service.
- **R9:** [PostgreSQL 17 row security](https://www.postgresql.org/docs/17/ddl-rowsecurity.html) - policy behavior and bypass boundaries.
- **R10:** [PostgreSQL 17 SELECT](https://www.postgresql.org/docs/17/sql-select.html) - SKIP LOCKED and result limiting.
- **R11:** [Microsoft Learn: HorizonDB Entra authentication](https://learn.microsoft.com/en-us/azure/horizondb/security/security-microsoft-entra-authentication) - identity-based database authentication.

