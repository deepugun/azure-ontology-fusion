# 07 — PostgreSQL, FactSlot, and bitemporal facts

## Mechanism

A FactSlot is the stable question; a fact version is an answer. An insurance limit slot might include the coverage identity, `limitAmount` predicate, `eachOccurrence` basis, and USD currency. The value is not part of slot identity. Otherwise every correction would create an unrelated question.

Every answer has valid and recorded intervals:

```text
valid_from <= business_time < valid_to
recorded_from <= knowledge_time < recorded_to
```

An endorsement can become effective on July 1 but arrive on July 15. Querying July 10 with knowledge time July 12 should return the pre-endorsement belief. The same business date with knowledge time July 16 should reflect the newly known endorsement. That is why “latest row” is insufficient.

Corrections close the old recorded interval, retain its history, and add the replacement plus any unaffected valid-time remainders. Concurrent writers must not both read the same revision and silently overwrite each other. The transaction locks or checks a slot revision, validates intervals, writes versions, and adds an outbox event atomically.

## Why explicit intervals; the alternative

SQL Server's system-versioned temporal feature is valuable for database change history. It does not independently supply the business-effective dimension or insurance correction semantics. We use explicit application intervals so valid-time splitting and historical questions are visible and testable.

An event-sourced design could derive every fact state from an append-only event log. It offers excellent replay but requires additional projection and event-versioning discipline. A relational version table with an outbox is simpler for this application's core access patterns. SQLite implements the original teaching fixture; PostgreSQL is the live transactional target. [Module 21](../21-postgresql-graph-projections/README.md) adds the real PostgreSQL rehearsal and graph consistency protocol.

## Read the code

Read `src/ontology_fusion/temporal.py`, the SQL schema/migration, and temporal tests. Find half-open comparisons, UTC normalization, optimistic revision checks, scope filtering, duplicate idempotency behavior, and interval splitting. An application schema migration is included; Azure database provisioning is not.

## Fifteen-minute exercise

Run the temporal tests for the same sample's limit. Draw a table with two business dates and two knowledge dates. Predict all four answers before reading assertions. Then test a correction inside an existing interval and explain why up to three current segments may result.

## Check your understanding

Recorded time should be assigned by the trusted commit path, not freely supplied by a caller trying to rewrite the audit trail. Clock injection in tests is a deterministic test facility, not a public backdating permission.

## Primary references

- [SQL temporal tables](https://learn.microsoft.com/en-us/sql/relational-databases/tables/temporal-tables)
- [Temporal queries](https://learn.microsoft.com/en-us/sql/relational-databases/tables/temporal/query-data)
- [SQL transaction locking and row versioning](https://learn.microsoft.com/en-us/sql/relational-databases/sql-server-transaction-locking-and-row-versioning-guide)

## Reproduce a withdrawal

Choose a reviewed fact and record its version ID, current business interval and evidence. Propose a withdrawal for part of that interval, then have a fact approver inspect and approve the exact digest. Read the same business instant at recorded times on either side of the approval. The earlier read retains the original evidence. The later read has a gap inside the withdrawn interval and preserves any flanking slices. Check the outbox event and replay a previously recorded assessment. [API procedure](../../docs/API_WORKFLOW.md#5-review-a-submission-assess-it-and-reproduce-the-decision) · [Regression tests](../../tests/test_retractions.py)
