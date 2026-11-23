# 21 - PostgreSQL graph projections: learn by proving the answer

## Learning outcome

Explain how a graph edge can be fast to traverse while still identifying the exact approved fact, evidence and two time coordinates supporting it. Then run the same endorsement through PostgreSQL and inspect the implementation.

This module uses PostgreSQL, psycopg, Python, RDFLib, RDF/TTL, SHACL and the existing Service Bus worker contract. It adds no graph database dependency.

## A focused 90-minute route

| Time | Read / do | Check your understanding |
| --- | --- | --- |
| 0-15 min | Design sections 3-5 | Distinguish ontology, observation, fact, assertion and generation |
| 15-30 min | Run the PostgreSQL rehearsal | Find the 2m / 3m / 2m answers and their canonical version IDs |
| 30-45 min | Read migration 004 and postgres_graph.py rebuild | Explain the composite FK and atomic active pointer |
| 45-60 min | Read snapshot and neighbors | Explain why rdf:type is not a business traversal edge |
| 60-75 min | Run focused tests | Explain stale history, rollback, RLS and duplicate behavior |
| 75-90 min | Read operations / scaling design | Describe when full rebuild should evolve into incremental projection |

These are study blocks, not a guarantee of mastery. Stop and inspect one assertion when a concept is unclear.

## 1. Start with five objects

| Object | Example | Where to inspect |
| --- | --- | --- |
| Ontology definition | Coverage has an EachOccurrenceLimit property | ontology/baseline/ontology.ttl |
| FactSlot | This coverage's each-occurrence limit in USD | temporal.py FactSlot |
| FactVersion | USD 2m for a valid interval, as known during a recorded interval | of_versions |
| Projected assertion | That version plus graph terms and canonical linkage | of_graph_assertions |
| Generation | Complete materialization of one source/ontology/projector state | of_graph_generations and of_graph_active |

A node is not a container into which all historical values can be flattened. Its displayed properties must come from time-filtered assertions.

## 2. Run and inspect

Follow [operations](../../docs/graph/OPERATIONS.md) to install the locked code and configure an explicitly disposable PostgreSQL database.

~~~bash
python scripts/demo_postgres_graph.py \
  --acknowledge-test-database \
  --output .local/postgres-graph-demo

python -m pytest -q tests/test_postgres_graph.py
~~~

Open report.json and snapshots.json. Find the August answer before and after November 15, and the March answer after November 15.

For one literal assertion, locate version_id, slot_key, qualifiers, literal_datatype, evidence, ontology_version and all four interval boundaries. Explain why the value alone is insufficient to identify the assertion.

The demo removes its temporary schema at the end. The retained JSON and RDF artifacts are deliberately sufficient for inspection; use a controlled development database if you want persistent interactive SQL exploration.

## 3. Follow one relationship

Read pipeline.py extraction_facts. Notice:

- Field values become typed literal facts.
- rdf:type uses a class IRI as its object.
- Business relationships use an entity IRI as their object.

Then inspect postgres_graph.py projected_assertion and _nodes. The projector marks literal, membership and relationship kinds. Traversal selects only reviewed business relationship predicates.

Exercise: explain why following Policy instance -> Policy class -> another Policy instance would be an invalid shortcut for an insurance relationship question.

## 4. Understand the transaction

Read PostgreSQLFactStore._session and PostgreSQLGraphProjector._session.

The source writer and graph builder cooperate on the same scope advisory lock. The builder reads canonical history, writes the complete generation and activates it in one transaction. Readers take the shared lock while checking freshness and fetching results.

Exercise: explain what happens if a correction arrives:

1. Before the builder takes its lock.
2. While the builder holds the lock.
3. Just after the builder commits.
4. After graph commit but before queue completion.

Answers: include it; make it wait; detect stale on the next strict query; replay and reuse the same generation.

READ COMMITTED is explicit because a waiting lock statement under REPEATABLE READ can establish a snapshot too early. The official isolation docs explain the underlying snapshot rules.

## 5. Understand two clocks

At valid_at August 1 and known_at November 10, the sample still has the older approved USD 2m belief. At the same business date but known_at November 20, the answer becomes USD 3m. At valid_at March 1 and known_at November 20, it remains USD 2m.

Exercise: predict both answers exactly at July 1 and November 15, then inspect the half-open-boundary test.

A generation created before correction is not automatically safe for a later historical query. Its copy of the older fact might still have an open recorded_to. That is why strict freshness covers historical reads too.

## 6. Why these technologies

| Choice | Why it fits | Other side of the decision |
| --- | --- | --- |
| PostgreSQL tables | Transactions, composite keys, typed values and one database | More explicit graph traversal work than a specialized graph engine |
| psycopg | Existing PostgreSQL adapter, parameterized SQL, explicit transactions | Requires disciplined connection lifecycle and schema migrations |
| Immutable generations | Replay, atomic activation and reproducible identity | Storage duplication and full rebuild cost |
| RDFLib | Existing standards-based RDF representation | RDF export does not itself supply a hosted graph database |
| SHACL | Explicit graph constraints before approval | Validates a chosen snapshot; not an automatic temporal theorem prover |
| Service Bus | Existing at-least-once worker path | Delivery acknowledgement is not graph freshness |
| Blob / OneLake | Immutable large evidence and portable graph artifacts | Separate retention and delivery boundaries from the database |

This lab uses ordinary PostgreSQL tables, foreign keys and bounded traversal. When assessing an extension for production, check the HorizonDB extension list for the selected major version.

## 7. The most useful failure cases

Read the focused tests and explain these failures in business terms:

- Another tenant's canonical version cannot be attached to this graph.
- Two versions cannot overlap in both clocks for one slot.
- A failed insertion cannot leave a half-new graph active.
- The same RDF triple can have two legitimate qualified assertions.
- A late queue event cannot rewind canonical history.
- A limit violation cannot be disguised as a complete result.
- A changed relationship target does not automatically retire the old target.

That final case is a canonical modeling gap: the relationship target is part of slot identity. Fixing it needs an approved temporal retraction/replacement command, not deletion of a derived edge.

## 8. What to learn next

Try the scoped HTTP and MCP reads and the opt-in graph query for chat in the [walkthrough](../../docs/WALKTHROUGH.md). The scope sequence for background activation, identity revocation and multi-release ontology mapping are proposed extensions in the [graph design](../../docs/graph/GRAPH_PROJECTION_DESIGN.md).

For production acceptance, verify the runtime role, TLS and private connectivity from the Azure host to the HorizonDB primary. Exercise Service Bus retry and renewal, restore and graph rebuild against the recorded workload and access policy. [HorizonDB migration](../../docs/HORIZONDB_MIGRATION.md)

## Primary learning references

- [PostgreSQL transaction isolation](https://www.postgresql.org/docs/17/transaction-iso.html)
- [PostgreSQL advisory locks](https://www.postgresql.org/docs/17/explicit-locking.html)
- [PostgreSQL row security](https://www.postgresql.org/docs/17/ddl-rowsecurity.html)
- [PostgreSQL recursive queries](https://www.postgresql.org/docs/17/queries-with.html)
- [RDF concepts](https://www.w3.org/TR/rdf11-concepts/)
- [SHACL](https://www.w3.org/TR/shacl/)
- [PROV-O](https://www.w3.org/TR/prov-o/)
- [HorizonDB extensions by PostgreSQL version](https://learn.microsoft.com/en-us/azure/horizondb/extensions/concepts-extensions-by-engine)
- [HorizonDB Microsoft Entra authentication](https://learn.microsoft.com/en-us/azure/horizondb/security/security-microsoft-entra-authentication)

