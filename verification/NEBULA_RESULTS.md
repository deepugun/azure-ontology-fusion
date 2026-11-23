# Nebula comparison verification

Evaluated November 23, 2026. The [feature inventory](../docs/NEBULA_COMPARISON.md) covers every feature ID in the pinned Nebula registry, including its repository-tooling feature. The feature-by-feature comparison uses upstream records and first-party implementations. The test fixtures in this repository are synthetic. Tenant-level acceptance, production model accuracy, latency and operating cost require separate measurements.

## Head-to-head results

Both products answered all 63 time-coordinate queries correctly on separate PostgreSQL 17.12 databases. Across nine business times and seven recording times, 48 queries returned the expected USD amount and 15 correctly found no fact. Both retained six historical versions, four open recorded segments, three split remainders and three outbox events after the same three writes. Both rejected a stale write and a zero-length interval.

Repeating an accepted operation showed a difference. On Fusion's candidate approval endpoint, replaying the same approval returned the original 13 version IDs and created zero additional events. On Nebula's individual fact-commit endpoint, repeating an initial proposal created one additional version and event. These operations differ in granularity. This result describes those two paths at the pinned revisions. It does not establish relative speed, extraction accuracy or the behavior of every commit path. [Inputs, routes and reproduction](nebula/README.md) · [Row-level results](nebula/results.json)

On November 23, 2026, the governed-evidence candidate based on `6989cbd` reproduced every saved temporal result against the same Nebula revision and PostgreSQL image. A separate check of Fusion’s public facts response inspected all 48 returned values. For 28 of them, the stored version closed after the requested recording time. The API returned `recorded_to: null` in every case, preserving what the caller could have known at that instant. [Matched fixture and reproduction](nebula/README.md) · [Historical withdrawal test](../tests/test_retractions.py)

## Fusion workflow checks

Run `python scripts/verify.py --output .local/nebula-review` with Python 3.12 and `FUSION_TEST_POSTGRES_DSN` pointing to a disposable PostgreSQL 17 database with migration 002 applied. Run `python scripts/export_openapi.py --check` to verify the published REST contract.

| Behavior | Observable result |
| --- | --- |
| Interpret the same document under two releases | One successful sequential conversion, two review candidates with distinct digests, and source and scope isolation. |
| Upload native Markdown or a binary document | Strict UTF-8 preserves Markdown offsets. An octet-stream PDF is sent with the correct media type through the mocked analyzer transport. |
| Repeat a cold upload concurrently | Independent valid extraction spans converge on one candidate. Both callers receive the same review digest. |
| Read a cited passage | The exact Unicode span matches the archived Markdown and the candidate digest. A changed archive or digest fails. |
| Read a policy across an endorsement | Both clocks control which version supplies the amount. The result cites the identity, relationship and answer evidence. |
| Compare two entity snapshots | Actual changes identify before/after versions and evidence. An over-budget selection fails explicitly. |
| Evaluate a $2.5 million minimum | The fixture's $2 million amount is below the minimum. Its approved $3 million endorsement meets it. Missing, ambiguous or incompatible inputs abstain. |
| Use the read-only MCP profile | Agent discovery omits feedback and side-effecting chat. Direct calls to those tools also fail. |

The Fusion release gate passed on Python 3.12 and PostgreSQL 17.12 with **457 tests and 19 subtests passed**, zero skips and 20 warnings. The 46 offline API evaluations comprised 25 chat quality cases, nine defensive cases and 12 policy evidence cases. Lint, compilation, wheel build and the single-submission regression passed. The production container built and its exported REST contract matched the published APIM OpenAPI file. The offline inventory checker verified all 69 IDs, statuses and specification paths against the pinned upstream checkout.

## Governed submission review and operator experiments

The November 23, 2026 review gate passed on Python 3.12 and PostgreSQL 17.12. Its 58 HTTP evaluations cover chat (25), defensive behavior (9), policy evidence (12) and the cross-feature submission review (12). The latter compiles a review plan, verifies its history, distinguishes a hypothetical amount from the approved limit, withdraws the supporting fact, and replays the earlier decision. A separate Chromium test exercised the gateway path, role checks, conflicts, source highlighting, entity history and navigation over a real PostgreSQL graph edge. [Review evaluations](../src/ontology_fusion/review_evals.py) · [Browser tests](../tests/test_policy_workbench.py)

| Qualification outside the production serving path | Recorded result |
| --- | --- |
| Exact pgvector search | PostgreSQL 17.12 and pgvector 0.8.7 passed 16 checks twice. Seven closer but ineligible fixture vectors were excluded. Three time slices returned $2M, $3M and $2M. The fixed vectors exercise scope and mechanics. [Procedure and results](nebula/PGVECTOR.md) |
| Graph heat ranking | Both methods placed the labeled target first on six of seven questions. Both scored 0.8571 for Recall@3 and MRR@3. Graph heat added 280 adjacency updates per nonempty query. The fixture provides no basis to promote it to production search. [Cost and per-query evidence](nebula/HEAT_RETRIEVAL.md) |
| Positive rule join | One pinned rule derived one link from two approved RDF premises. Withdrawing a premise removed that result at the later recording time. The earlier result remained reproducible. [Procedure and evidence](nebula/POSITIVE_JOIN.md) |

The product-wide retrieval comparison still requires independently labeled data and equivalent authorized exports from both deployments. The first-party scorer reports Recall@k, MRR@k, citation correctness, duplicate positions and forbidden results. Live Azure acceptance and the business owner's GL policy validation remain separate. [Holdout scoring procedure](nebula/RETRIEVAL_SCORING.md) · [Tenant acceptance](../docs/LIVE_ACCEPTANCE.md)
