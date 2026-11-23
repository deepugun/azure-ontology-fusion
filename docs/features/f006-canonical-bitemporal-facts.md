# F006 — Canonical bitemporal facts

A fact version has a business-valid interval and a recorded interval. A later review can change the answer for an earlier business date while preserving what was known before that review.

1. Retrieve the staged candidate at `GET /knowledge/{kb}/submissions/{id}/reviews/{run_id}`. A `Fact.Approver` sends `decision`, `rationale` and the exact `candidate_sha256` to the same route with POST. Check for `committed`, `fact_count` and `version_ids` or a `rejected` receipt. An approved commit writes the batch and its projection events transactionally.
2. Call `GET /knowledge/{kb}/submissions/{id}/facts` with timezone-aware `valid_at` and `known_at`. Keep the business date fixed and change the knowledge date across a recorded correction. Inspect the returned value, source evidence and version IDs.
3. To correct a committed value, an ingester posts the original run ID, field name, value, verbatim quote and effective date to the sibling `…/corrections` route. Review and approve this new candidate. Earlier time coordinates can still retrieve the prior version. [Request shapes](../../deploy/apim/openapi.json)

**Validation.** In the existing single-submission fixture, the August limit changes from USD 2 million to USD 3 million after review, and March stays at USD 2 million. For a live run, use its actual recorded timestamps. Check stale revisions and replay with the restricted runtime role on the HorizonDB primary. [HorizonDB cutover](../HORIZONDB_MIGRATION.md) [Temporal tests](../../tests/test_temporal.py) · [PostgreSQL tests](../../tests/test_postgres_backend.py) · [Evaluation workflow](../evals/API_EVALUATION.md)
