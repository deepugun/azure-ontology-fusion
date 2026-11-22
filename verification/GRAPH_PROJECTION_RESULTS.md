# Graph projection delivery: actual verification

## Result

The final clean-environment gate passed: **179 tests, 11 subtests, zero skipped cases, zero failures**. Pytest emitted **20 warnings**. Lint, compilation, wheel build and the original single-submission rehearsal also passed.

The new focused graph suite contains **20 tests**: 17 use real PostgreSQL and three cover constructor/authorization boundaries. Seven additional CLI tests check executable help, role separation, verified scope binding and bounded argument wiring.

The local PostgreSQL server was **16.2**. Application code is written for PostgreSQL 15+ features, but this execution does not prove compatibility with every supported engine version or Azure configuration.

## Execution and retained evidence

The verification runner's UTC timestamp is retained unchanged in [graph/report.json](graph/report.json). Source and result files are included in this archive; no remote GitHub workflow or Azure deployment is implied.

The environment was created fresh from requirements.lock and the project installed editable without dependency resolution. The PostgreSQL driver was psycopg 3.3.9. A scratch-only PostgreSQL binary distribution supplied the local test server; it is not an application dependency and is not included in the package.

Because execution commands use isolated network namespaces, the local verification launcher started PostgreSQL and ran the checks in the same process tree. PostgreSQL listened only on loopback; the temporary database contained synthetic data.

The repository gate itself was:

~~~bash
python scripts/verify.py --output .local/verification-graph-final
~~~

FUSION_TEST_POSTGRES_DSN was supplied by the temporary test launcher. It is deliberately absent from the retained report.

| Gate | Actual result |
| --- | --- |
| Ruff over src, tests, scripts and notebooks | Passed |
| Python compilation | Passed |
| pytest | 179 passed; 11 subtests passed; zero skipped |
| Wheel build | Passed: azure_ontology_fusion-0.2.0-py3-none-any.whl |
| Original one-submission local rehearsal | Passed |
| Focused PostgreSQL graph suite | 20 passed |
| New graph CLI boundary/help tests | 7 passed |
| PostgreSQL single-submission rehearsal | Passed |
| Technical diagram generation | Passed; SVG parsed; two PDF pages rendered and visually reviewed |
| Azure tenant integration | Not run |
| Remote GitHub Actions / publication | Not run |

## Meaningful graph checks

The suite covers:

- Exact 2m / 3m / 2m temporal answers and half-open boundaries.
- Stable version, slot, evidence, qualifier and ontology linkage.
- Same bare RDF triple with different qualified assertions.
- Class membership excluded from business traversal.
- Missing and stale generations; source recorded_to closure.
- Duplicate and concurrent rebuild convergence.
- Generation identity independent of physical database row order.
- Atomic rollback when projection insertion fails.
- Scope authorization before opening a connection.
- Composite foreign-key rejection across scopes.
- RLS with missing and wrong context under a nonowner, nonbypass role.
- A lock waiter reading the newly committed state after acquiring its lock.
- Corrupt canonical temporal overlap rejection.
- Incomplete cached-generation rejection, including stale diagnostic reads and replay.
- Rejection of already-mutated ontology bundles and detachment from later caller mutation.
- SQL-side source-byte rejection before payload queries when qualifiers repeat across history.
- Explicit traversal and response limits.

These tests use the existing single submission and synthetic scope, timing, corruption and failure variants. They are not a broader document benchmark.

## PostgreSQL rehearsal outcome

The rehearsal calls the actual Pipeline, approval operations and PostgreSQLFactStore. Extraction and the Fabric snapshot use deterministic fixtures.

| Observation | Actual value |
| --- | --- |
| Sample count | 1 |
| Canonical versions before correction | 26 |
| Canonical versions after correction | 28 |
| August 1 valid / November 10 known | USD 2,000,000 |
| August 1 valid / November 20 known | USD 3,000,000 |
| March 1 valid / November 20 known | USD 2,000,000 |
| Strict stale projection rejected | Yes |
| Duplicate generation reused | Yes |
| Traversed business graph | 3 entity nodes, 2 relationships |
| RDF history round trip | Passed |
| Temporary schema removed | Yes |
| Live cloud services called | No |

Retained examples are under [examples/generated/postgres-graph](../examples/generated/postgres-graph/README.md).

## Warnings and limits

The 20 warnings are retained in graph/check-3.log. They include RDFLib parser/serializer deprecations, a Starlette TestClient/httpx deprecation, pytest namespace introspection and a Pydantic settings forward-reference warning from the existing MCP path. They did not fail the gate; they are not being reported as resolved.

No load benchmark, high-availability/failover test, production data migration, database-wide tenant isolation assessment, managed-identity token lifecycle test, live broker delivery, deployed LLM evaluation or end-to-end chatbot red-team campaign was performed in this change.

The graph source and integrity checks are real local tests. They do not certify complete enterprise production readiness.

## What changed beyond the new projection files

The live runtime exposes the graph service and CLI commands; the existing worker accepts an explicit PostgreSQL target. The canonical PostgreSQL adapter now selects READ COMMITTED explicitly and bounds lock/statement timeouts.

The PostgreSQL driver is pinned and included in the regenerated hash lock. The existing optional Fabric ODBC dependency was restored to the Azure extra because its source reader still needs it. An existing CLI credential-import shadowing issue was fixed. Three older files received formatting-only fixes so the repository's required lint gate passes.

Current README, architecture, capability, backend and skilling guidance was updated where it still described Azure SQL as the live target. Older historical verification records remain historical.

## Remaining implementation work

- Canonical temporal relationship retraction/replacement.
- Multi-release ontology compatibility and stronger canonical release-digest linkage.
- Cross-submission identity projection and temporal revocation.
- Direct graph API/MCP/chatbot routing.
- Incremental scope-sequence projection and background fenced activation.
- Automated generation retention and comprehensive erasure.
- Deployment-specific roles, canonical RLS, identity, auditing and Azure operational acceptance.

See the [complete design](../docs/graph/GRAPH_PROJECTION_DESIGN.md) and [operations guide](../docs/graph/OPERATIONS.md).

