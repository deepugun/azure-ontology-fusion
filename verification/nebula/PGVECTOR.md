# Exact pgvector retrieval over an approved snapshot

The operator qualification passed **16 checks** on PostgreSQL 17.12 with pgvector 0.8.7. It selected the approved occurrence limit before and after an endorsement, excluded seven closer but ineligible vectors and reproduced identical ranking when the rows were inserted in reverse order. Two independent runs against fresh schemas produced byte-identical reports. [Qualification script](run_pgvector.py) · [Recorded results](pgvector-results.json)

## What was measured

The existing synthetic insurance submission and its paired Fabric row produced eight historical versions of the three selected predicates. The fixture assigns fixed three-component vectors to the full IRIs of the occurrence limit, aggregate limit and currency. It uses one fixed query vector and exact Euclidean distance. This tests candidate selection, SQL distance ordering and provenance.

| Business time | Knowledge time | Top-ranked approved occurrence limit |
| --- | --- | ---: |
| August 1, 2026 | November 10, 2026 | USD 2,000,000 |
| August 1, 2026 | November 20, 2026 | USD 3,000,000 |
| March 1, 2026 | November 20, 2026 | USD 2,000,000 |

1. The ranker uses the application's `Knowledge.Read` and submission authorization and requests a canonical snapshot for the three predicates. The existing store applies both half-open time intervals and caps the selection at 200 versions and 512 KiB. An ungranted knowledge base or missing reader role is denied. The second synthetic tenant and the instant before the first approval return no ranked rows. [Scope checks](../../src/ontology_fusion/document_visibility.py) · [Canonical selection](../../src/ontology_fusion/temporal.py)
2. A temporary `vector(3)` table records scope, canonical version ID, content digest, fixture model and revision, vocabulary fingerprint and the ontology bundle digest used to seed the fixture. The content digest covers the semantic slot, value, ontology version label and evidence records. The ranker joins the exact authorized version/content pairs and applies all remaining pins in a PostgreSQL `MATERIALIZED` common table expression. Only that relation reaches the distance operator. The script seeds and freezes its private fixture before querying.
3. Each decoy has zero distance, beating the eligible winner at 0.125. The seven variations change one pin apiece — scope, version ID, content, model, model revision, vocabulary or ontology digest. The two remaining eligible predicates tie. Sorting tied distances by canonical version ID under C collation gives stable results across insertion orders.
4. The ranker rejects a two-dimensional query, a string component and a non-finite component. PostgreSQL independently rejects a two-component value cast to `vector(3)` with SQLSTATE `22000`.

The experiment uses a temporary relation and a sequential exact scan. Learned embeddings, approximate indexes, retrieval quality on independently labeled questions, latency under load, persistence after model changes and Azure managed-service acceptance remain unmeasured. No serving endpoint reads this table. [Retrieval scoring protocol](RETRIEVAL_SCORING.md) · [pgvector documentation](https://github.com/pgvector/pgvector)

## Run on a disposable database

Use the repository's locked Python 3.12 environment. Supply a **disposable PostgreSQL 17** database with the `vector` extension already installed and schema/table creation privileges for the test operator. The runner creates a random application schema using the existing PostgreSQL rehearsal, creates a session-temporary vector table and removes the fixture schema on exit. It uses the synthetic submission only. [Python setup](../../README.md) · [Schema isolation](../../scripts/demo_postgres_graph.py)

If you already have this test database, set `FUSION_TEST_POSTGRES_DSN` to its libpq connection settings and run the last Python command below. The following Bash example starts a fresh loopback-only test container using the tested Debian image and PGDG package. It requires Docker, OpenSSL and package-repository access. Set `RESULT` to a path that does not exist.

```bash
set -euo pipefail
RESULT=.local/pgvector-qualification.json
mkdir -p .local
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
container=$(docker run -d --rm -e POSTGRES_PASSWORD -e POSTGRES_DB=fusion_qual \
  -p 127.0.0.1::5432 postgres@sha256:223efeb196329b55b3b9a13db144956411dbc18e727e59f681c3e0aede6475cf)
trap 'docker stop "$container" >/dev/null' EXIT
docker exec "$container" apt-get update -qq
docker exec "$container" apt-get install -y --no-install-recommends postgresql-17-pgvector=0.8.7-1.pgdg13+2
docker exec "$container" psql -X -U postgres -d fusion_qual -v ON_ERROR_STOP=1 -c 'CREATE EXTENSION vector'
address=$(docker port "$container" 5432/tcp)
export PGPASSWORD="$POSTGRES_PASSWORD"
export FUSION_TEST_POSTGRES_DSN="host=127.0.0.1 port=${address##*:} dbname=fusion_qual user=postgres"
python verification/nebula/run_pgvector.py --output "$RESULT"
```

A passing JSON report gives the actual server and extension versions, snapshot coordinates, ordered fact version IDs, release and vocabulary digests, and the individual check names. A failed expectation exits nonzero. The fixture-role checks use a synthetic principal in-process. Live Entra, production grant policy and tenant-specific data require separate validation.
