# F013 - PostgreSQL graph projection and traceable traversal

On Azure, the live graph is a derived projection in the same HorizonDB database as the canonical facts. The scoped API supports rebuilds and time-filtered reads. [Architecture](../graph/GRAPH_PROJECTION_DESIGN.md) · [Operations](../graph/OPERATIONS.md)

## Follow a relationship through the API

1. After schema 004 is applied and the submission has approved facts, an ingester calls `POST /knowledge/{kb}/submissions/{id}/graph/rebuild`. Keep the returned generation ID. Repeating the rebuild for identical input can reuse the generation.
2. A reader calls the sibling `GET …/graph/snapshot` route with `valid_at` and `known_at`. Inspect `assertions` for a relationship and copy its complete subject and predicate IRIs. Keep its canonical version ID to check the traversal result.
3. Call `GET …/graph/neighbors` with those same clocks, the subject as `start_iri`, and the approved relationship in the repeated `predicate` query parameter. Begin at depth 1. Verify the edge's supporting version and scope. A missing active generation returns 404, a stale one returns 409, and exceeding the response budget returns 422. Rebuild after a canonical change, or narrow the traversal when the budget is exceeded. [REST contract](../../deploy/apim/openapi.json)

## Problem and value

Connected queries must retain the meaning, evidence, approval history and two time dimensions of canonical facts. A flattened current edge can lose qualifiers or cite a superseded fact. A second database can create additional synchronization and operating complexity.

This feature persists graph generations in the same PostgreSQL database and makes every projected assertion traceable to a canonical version in the same tenant / knowledge-base / submission scope.

## Functional contract

| ID | Requirement | Acceptance evidence |
| --- | --- | --- |
| GP-01 | Project literals, relationships and class membership distinctly | Type assertions excluded from traversal |
| GP-02 | Preserve canonical version/slot, qualifiers, evidence and original release label | Assertion round-trip comparison |
| GP-03 | Apply both half-open time intervals | 2m / 3m / 2m sample and exact boundary cases |
| GP-04 | Activate a complete generation atomically | Injected insertion failure leaves previous active generation |
| GP-05 | Rebuild deterministically and idempotently | Duplicate/concurrent/physical-row-order cases converge |
| GP-06 | Detect closed recorded intervals and stale history | Strict query fails after approved correction |
| GP-07 | Bind source and projection to the same scope | Authorization before SQL, composite FK, nonowner RLS cases |
| GP-08 | Bound response and traversal work | Predicate allowlist, depth, node, edge, source count/byte budgets |
| GP-09 | Support existing queue worker lifecycle | Explicit --projection postgres target, completion after commit |
| GP-10 | Preserve qualified assertions despite identical triples | Two qualifiers remain two assertions |
| GP-11 | Detect structurally corrupt source/cache | Temporal-overlap and completeness failure cases |
| GP-12 | Serve scoped graph reads to HTTP, MCP and chat clients | Authenticated role and knowledge-base checks, caller-bound scope, strict freshness and traversal bounds |

## Inputs

An approved OntologyBundle; a fresh PostgreSQL connection factory; an independent scope authorizer; canonical tables created by migration 002. Query timestamps must be timezone aware. Entity/predicate identifiers must be full IRIs. The source must fit the bounded scope and single-release contract.

## Outputs

A generation manifest, snapshot assertion collection, or bounded outgoing neighborhood. Responses identify the canonical fingerprint, ontology digest, projector contract, time coordinates and freshness. Assertions include canonical version IDs; nodes retain supporting version IDs.

Use the scoped HTTP snapshot and neighbors routes or the MCP tools `graph_snapshot` and `graph_neighbors` from a configured PostgreSQL runtime. Chat accepts an optional `graph_query` alongside its usual canonical facts. See the [walkthrough](../WALKTHROUGH.md).

Snapshot limits fail explicitly. Neighborhood completeness is limited to the selected predicate set, outgoing direction and requested depth.

## Security and failure contract

Parameterized SQL; no model-generated executable queries; independently authorized scope; transaction-local scope context; projection table RLS; typed safe integrity errors. Data values and source quotations are not deliberately logged.

RLS is defense in depth for a trusted application. It is not independent authentication for arbitrary SQL users. Existing canonical tables and delegated external-source ACLs need their own production configuration.

## Out of scope

Arbitrary OWL entailment, cross-submission identity merges, automatic semantic migration, relationship retraction commands, native SPARQL endpoint, Cypher extension, unbounded portfolio analysis, automatic generation garbage collection, and Azure infrastructure provisioning.

## Verification

The PostgreSQL and HTTP tests cover freshness, traversal limits and time boundaries with the synthetic submission. Check the deployed nonowner role, managed network and worker separately during tenant acceptance. [PostgreSQL tests](../../tests/test_postgres_graph.py) · [HTTP tests](../../tests/test_graph_api.py) · [Recorded database verification](../../verification/GRAPH_PROJECTION_RESULTS.md) · [API evaluation](../evals/API_EVALUATION.md)

