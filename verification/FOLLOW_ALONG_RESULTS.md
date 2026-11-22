# Follow-along verification

The [application-validation workflow](https://github.com/deepugun/azure-ontology-fusion/actions/workflows/ci.yml) records results per revision, including the wheel build and production image checks. The [first-party review run](https://github.com/deepugun/azure-ontology-fusion/actions/runs/45063904788) passed the PostgreSQL-backed suite and verified an inferred type inside the offline image.

## Original follow-along run

On November 22, 2026, the verification gate passed under Python 3.12.14 against a disposable PostgreSQL 16.16 container. The test database had the canonical schema applied. Graph integration tests used temporary schemas.

- `python scripts/verify.py --output .local/verification-follow-along` passed lint, compilation, 179 tests and 11 subtests, wheel build and a fresh local replay. Pytest reported 20 warnings and zero skips.
- `python scripts/demo_postgres_graph.py --acknowledge-test-database --output .local/postgres-follow-along` produced the PostgreSQL graph report, time snapshots, neighborhood and RDF history. The temporary schema was removed.
- `ontology-fusion validate --ontology ontology/baseline --output .local/follow-along-contracts` emitted the baseline contracts.
- The local HTTP server returned the UI and all three documented chat requests returned the expected cited document values of USD 2 million, USD 3 million and USD 2 million.

Azure and Fabric tenant checks remain pending. The graph rehearsal used a real PostgreSQL engine with fixture extraction and Fabric input.
