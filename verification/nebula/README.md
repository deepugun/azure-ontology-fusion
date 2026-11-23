# Matched canonical-fact behavior

On November 23, 2026, both products returned the expected USD limit or absence at all **63** combinations of business time and recorded time. Each ran its own migrations and data in a separate database on the same disposable PostgreSQL 17.12 instance. The source revisions were Fusion `4a5a40e7227a70ba14fa1f987e2555f233f2cd80` and Nebula `eac6b5a72d028da09d79f0e2cde0262a4b4e5f5a`.

This compares the Fusion HorizonDB release baseline with Nebula's F0008 `fact-temporal/v1` identity-v1 slot implementation. The Nebula source revision is dated November 22, 2026. The fixture covers `PRESENT` USD money with explicit UTC day boundaries and a known open or bounded end. Unknown validity, end evidence revisions, typed absence and other reasoning or deployment features require separate cases. [Observed results](results.json) · [Harness](run_temporal.py)

The fixture committed one policy limit three times. Each write had synthetic evidence. Nebula used its fixed-clock `CanonicalCommitService` fixture with `FactAnswerPolicy`. Fusion passed the same acceptance instant to `PostgreSQLFactStore.commit`. Each side reopened database transactions for reads. Both implementations used their actual canonical commit services and PostgreSQL transactions. Each read used the production route through an in-process HTTP client. Fusion called `GET /knowledge/{knowledge_base}/submissions/{submission_id}/facts?valid_at=…&known_at=…`. Nebula called `GET /facts/{slot_id}?validAsOf=…&knownAsOf=…`. Fusion's fixture verifier supplied a scoped reader. Nebula's test authority supplied a service principal with a scoped grant. [Fusion fact store](https://github.com/deepugun/azure-ontology-fusion/blob/4a5a40e7227a70ba14fa1f987e2555f233f2cd80/src/ontology_fusion/temporal.py) · [Nebula v1 integration fixture](https://github.com/gajakannan/nebula-insurance-brain/blob/eac6b5a72d028da09d79f0e2cde0262a4b4e5f5a/engine/tests/fixtures/temporal/harness.py)

| Write | Effective interval, UTC | Accepted at, UTC | USD amount |
| --- | --- | --- | ---: |
| Initial | January 1, 2026 onward | January 10, 2026 at 16:00 | 2,000,000 |
| Endorsement | June 1, 2026 onward | June 14, 2026 at 15:00 | 5,000,000 |
| Bounded correction | June 10 through June 30, 2026 | July 10, 2026 at 15:00 | 3,000,000 |

All 63 cells matched the independent expected value. The matrix shows those values in millions of USD. The JSON preserves exact UTC coordinates and each product’s result. Every date in the column headings starts at 00:00 UTC. The minus sign marks one microsecond before the boundary. An empty result is marked ∅. Fusion returned HTTP 200 with an empty collection on its submission query for those 15 cells. Nebula returned HTTP 404 on its individual slot query. Both returned HTTP 200 with one value for the remaining 48.

| Recorded time | Jan 1− | Jan 1 | Jun 1− | Jun 1 | Jun 10− | Jun 10 | Jul 1− | Jul 1 | Jan 1, 2027 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before initial acceptance | ∅ | ∅ | ∅ | ∅ | ∅ | ∅ | ∅ | ∅ | ∅ |
| At initial acceptance | ∅ | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| Just before endorsement acceptance | ∅ | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |
| At endorsement acceptance | ∅ | 2 | 2 | 5 | 5 | 5 | 5 | 5 | 5 |
| Just before correction acceptance | ∅ | 2 | 2 | 5 | 5 | 5 | 5 | 5 | 5 |
| At correction acceptance | ∅ | 2 | 2 | 5 | 5 | 3 | 3 | 5 | 5 |
| January 1, 2030 | ∅ | 2 | 2 | 5 | 5 | 3 | 3 | 5 | 5 |

| Check | Expected | Fusion observed | Nebula observed |
| --- | --- | --- | --- |
| Persisted history after the three writes | 6 historical rows total, 4 currently known segments, 3 retained pieces with split lineage, 3 outbox events | 6 / 4 / 3 / 3 | 6 / 4 / 3 / 3 |
| Stale expected revision or predecessor | Reject and preserve version/event counts | Store raised a temporal conflict | HTTP 409 `stale_version` |
| Zero-width effective interval | Reject and preserve version/event counts | Fact input rejected the interval | HTTP 422 `end_state_invalid` |
| Repeat the same HTTP operation as the same test principal | Observe whether the operation returns the same receipt and whether version/event counts increase | Candidate approval twice returned HTTP 200 with identical receipts and all 13 original version IDs. The first call created 13 versions and 13 events. The second created none. | The individual fact commit returned HTTP 201 twice with distinct commit IDs. The second call created one additional version and one event. |

For the separate HTTP repeat, Fusion's test ingester used `PUT /knowledge/insurance/submissions/submission-001/documents/submission-001` with the repository's synthetic Markdown submission. Its test fact approver posted the identical candidate digest, decision and rationale twice to `/knowledge/insurance/submissions/submission-001/reviews/{run_id}`. Nebula's test service principal posted the identical initial `fact-answer/v1` USD-limit proposal and JSON `idempotency_key` twice to `/facts/{slot_id}/commits` on a fresh slot. The proposal had no expected predecessor. The route passes the body key to the commit proposal. Neither route declares a caller-supplied idempotency header. Fusion also returned the original event with zero additional writes on a separate repeat at the store boundary. [Fusion review path](https://github.com/deepugun/azure-ontology-fusion/blob/4a5a40e7227a70ba14fa1f987e2555f233f2cd80/src/ontology_fusion/pipeline.py) · [Nebula route](https://github.com/gajakannan/nebula-insurance-brain/blob/eac6b5a72d028da09d79f0e2cde0262a4b4e5f5a/engine/apps/api/src/brain_api/routes/facts.py) · [Required body field](https://github.com/gajakannan/nebula-insurance-brain/blob/eac6b5a72d028da09d79f0e2cde0262a4b4e5f5a/planning-mds/schemas/canonical-commit-request.schema.json)

Nebula's accepted ADR-0041 establishes atomic commit and recovery of an interrupted **projector**. ADR-0069 describes internal commits as idempotent, and planned F0018 explicitly calls for testing duplicate outputs and commit retries. The F0008 route contract specifies the key field and leaves response behavior on duplicate requests unspecified. The observed repeat concerns only the two stated HTTP operations. The exercise used fixture identities and extraction, with live Entra authentication, cloud services, concurrency, throughput and latency outside its scope. [ADR-0041](https://github.com/gajakannan/nebula-insurance-brain/blob/eac6b5a72d028da09d79f0e2cde0262a4b4e5f5a/planning-mds/architecture/decisions/ADR-0041-atomic-semantic-commit-and-projection-delivery.md) · [ADR-0069](https://github.com/gajakannan/nebula-insurance-brain/blob/eac6b5a72d028da09d79f0e2cde0262a4b4e5f5a/planning-mds/architecture/decisions/ADR-0069-action-attempts-and-uncertain-outcomes.md) · [F0018](https://github.com/gajakannan/nebula-insurance-brain/blob/eac6b5a72d028da09d79f0e2cde0262a4b4e5f5a/planning-mds/features/F0018-canonical-commit-service-and-action-authorization/README.md)

## Reproduce the comparison

1. Prepare separate checkouts at the revisions above, Docker, Python 3.12, Python 3.13 and uv. Run the commands below from the checkout containing this harness. Set `FUSION_ROOT` and `NEBULA_ROOT` to the pinned checkouts. The proof used Python 3.12.14 and 3.13.5.
2. Install each checkout's locked dependencies into a separate temporary environment. The Nebula fixture uses its temporal, persistence, HTTP and test packages.
3. Pull the pinned PostgreSQL image and run the harness. It creates two fresh databases inside one loopback-only published container, passes the port and a small set of process settings to the product subprocesses and removes the container and volume on exit. A successful run exits zero. Compare the emitted JSON with the saved results.

```bash
export FUSION_ROOT=/path/to/pinned-fusion
export NEBULA_ROOT=/path/to/pinned-nebula
COMPARE_DIR=$(mktemp -d)
export COMPARE_DIR
uv venv --python 3.12.14 "$COMPARE_DIR/fusion"
uv pip install --python "$COMPARE_DIR/fusion/bin/python" \
  --require-hashes -r "$FUSION_ROOT/requirements.lock"
uv venv --python 3.13.5 "$COMPARE_DIR/nebula"
python3.13 - <<'PINS'
import os, pathlib, tomllib
lock = pathlib.Path(os.environ["NEBULA_ROOT"]) / "engine/uv.lock"
packages = tomllib.loads(lock.read_text())["package"]
pins = sorted({p["name"] + "==" + p["version"] for p in packages if "registry" in p["source"]})
(pathlib.Path(os.environ["COMPARE_DIR"]) / "constraints.txt").write_text("\n".join(pins) + "\n")
PINS
uv pip install --python "$COMPARE_DIR/nebula/bin/python" -c "$COMPARE_DIR/constraints.txt" \
  alembic asyncpg 'psycopg[binary]' pytest fastapi httpx2 pyyaml jsonschema casbin pydantic 'pyjwt[crypto]'
IMAGE=postgres:17@sha256:223efeb196329b55b3b9a13db144956411dbc18e727e59f681c3e0aede6475cf
docker pull "$IMAGE"
python3 verification/nebula/run_temporal.py --fusion-root "$FUSION_ROOT" --nebula-root "$NEBULA_ROOT" \
  --fusion-python "$COMPARE_DIR/fusion/bin/python" --nebula-python "$COMPARE_DIR/nebula/bin/python" \
  --image "$IMAGE" > "$COMPARE_DIR/results.json"
diff -u verification/nebula/results.json "$COMPARE_DIR/results.json"
```

## Additional operator qualifications

Use the [pgvector procedure](PGVECTOR.md) for exact scoped ranking in a disposable database, the [positive rule join](POSITIVE_JOIN.md) for a versioned premise trace, or the [graph heat experiment](HEAT_RETRIEVAL.md) for a matched lexical and diffusion comparison. Use the [retrieval scorer](RETRIEVAL_SCORING.md) once authorized ranking exports and independent labels are available for both deployments.
