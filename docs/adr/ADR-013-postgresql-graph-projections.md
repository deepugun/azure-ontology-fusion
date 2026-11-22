# ADR 013 - Assertion-centric graph generations inside PostgreSQL

**Date:** November 21, 2026  
**Status:** accepted for bounded submission scopes; scaling extensions remain proposed.

## Context

Canonical approval, bitemporal correction, optimistic revisions and an outbox already live in PostgreSQL. Existing RDF exports are portable but are not a persistent database graph query surface. The user requires PostgreSQL as the sole live application database and exact graph-to-canonical traceability.

## Decision

Persist one assertion per canonical fact version, grouped in immutable generations. Represent relationships as assertion rows with entity targets; retain literals and class memberships separately. Use composite scope/version/slot foreign keys.

Rebuild a bounded submission under the same exclusive transaction advisory lock as canonical writes. Explicitly use READ COMMITTED and read source rows after acquiring the lock. Activate the complete generation in that transaction. Strict reads use the shared lock and compare a complete canonical fingerprint.

Reuse the existing Service Bus worker through its rebuild contract. Keep PostgreSQL persistence and RDF artifact export as explicit targets. Do not equate publisher delivery acknowledgement with consumer freshness.

## Why

This preserves qualifiers, both clocks and evidence while providing a small, reviewable consistency protocol. It avoids duplicating authority and avoids inventing a global commit sequence from existing per-slot revisions or timestamps.

## Alternatives and costs

| Alternative | Benefit | Cost / reason deferred |
| --- | --- | --- |
| Apache AGE | Cypher and richer native graph traversal | Additional extension lifecycle and conformance work; not necessary for bounded queries |
| External graph database | Specialized graph execution and scaling | Another live database, contrary to the current storage decision |
| Flat node properties | Convenient UI rendering | Loses explicit time/provenance unless extra machinery is added |
| Incremental event deltas | Less rebuild work | Requires precise source sequence, gap handling, close/update semantics and reconciliation |
| Background snapshot build | Shorter write lock | Requires source capture and fenced activation protocol |

Full generation rebuilds duplicate stored rows and hold a scope lock. Strict fingerprint checks scan scope history. These are accepted initial costs, not claims of unlimited scale.

## Consequences

No silent stale answers; no automatic identity merges; no arbitrary OWL reasoning. The first implementation supports one pinned ontology release label per scope. Relationship retraction and multi-release semantics require canonical / governance extensions.

Projection tables have RLS, but the shared application scope setting is not safe authentication for untrusted SQL. Role grants, canonical isolation, managed identity and live operational checks remain deployment responsibilities.

## Review trigger

Revisit after measurements show that bounded scope rebuilds or fingerprint scans fail agreed latency / throughput objectives, or the business requires knowledge-base-wide traversal, multi-release history or graph algorithms.

See [deep design](../graph/GRAPH_PROJECTION_DESIGN.md) and [verification](../../verification/GRAPH_PROJECTION_RESULTS.md).

