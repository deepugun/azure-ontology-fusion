# Follow one submission

Use the HTTP contract to follow one coverage limit from a source quote to an approved historical answer. On an existing test gateway, begin with the authorized API URL, knowledge base and reader header file described in the [API workflow](API_WORKFLOW.md). The dates and amounts below apply to the supplied synthetic rehearsal.

## Prepare a repeatable local run

From a clean checkout with Python 3.12, install the locked dependencies. The following commands use Bash.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
python scripts/evaluate_api.py --output .local/evals/report.json
```

Open the resulting report and find the chat cases for the same business date before and after the endorsement was recorded. Predict the two approved limits, then inspect the observed results. Use the evaluation guide for the case definitions, report fields and gateway requirements. [API evaluation](evals/API_EVALUATION.md)

For an interactive copy of the same scenario, seed a fresh data directory and start the local HTTP server. Both processes use synthetic application identity and fixture inputs. Keep the server running and use a second shell for HTTP calls.

```bash
ontology-fusion demo --output .local/demo
ontology-fusion --data .local/demo serve --port 8000
```

Open the [local API explorer](http://127.0.0.1:8000/docs). Read `GET /ontology/insurance` and find the full predicate IRI for `eachOccurrenceLimit`. The approved profile digest identifies the vocabulary used by the application.

## 1. Trace the artifacts

```mermaid
flowchart LR
    O["Corpus TTL and Fabric TTL"] --> R["Reconcile and steward review"]
    R --> S["Approved profile, JSON Schema and SHACL"]
    D["Submission → parser → archived Markdown"] --> E["Extract fields and source spans"]
    S --> E
    F["Fabric snapshot → reviewed bindings"] --> C["Staged candidates"]
    E --> C
    C --> A["Digest-bound approval"]
    A --> T["Bitemporal facts and outbox"]
    T --> G["RDF or PostgreSQL graph"]
    T --> Q["Cited answers"]
    I["Optional retrieval sources"] --> Q
    Q --> B["Feedback"]
    B --> C
```

| Checkpoint | Inspect | Expected behavior |
| --- | --- | --- |
| Vocabulary | `ontology-reconciliation.json` and `ontology-release/` | Compare definitions by full IRI. The synthetic release binds the extraction schema and graph shapes to its digest. |
| Evidence and review | Find `run_id`, `fabric_run_id` and `correction_run_id` in `demo-report.json`. Use the archived records under `.local/demo` or the API review route. | The document, mapped Fabric values and endorsement yield separate reviewable candidates. Approval checks the exact candidate digest. |
| Approved history | `temporal_checks` in `demo-report.json` | August changes from 2 million to 3 million as knowledge advances. March remains 2 million. |
| Answer and feedback | `chat-before.json`, `chat-after.json`, and `feedback` in the report | Citations point to the evidence. The feedback reaches a correction candidate and is resolved through approval. |
| Projection | `graph` in the report | The snapshot represents approved facts at the specified times. History preserves superseded assertions and provenance. |

The demo orchestrator is [demo.py](../src/ontology_fusion/demo.py). Follow [pipeline.py](../src/ontology_fusion/pipeline.py) for staging, review and projection, [temporal.py](../src/ontology_fusion/temporal.py) for approved history, and [chat.py](../src/ontology_fusion/chat.py) for citation assembly.

## 2. Repeat the question with one change

Save this request as `.local/question.json` while the API is serving `.local/demo`.

```json
{
  "knowledge_base": "insurance",
  "submission_id": "submission-001",
  "question": "What is the each occurrence limit?",
  "valid_at": "2026-08-01T00:00:00Z",
  "known_at": "2026-11-10T00:00:00Z"
}
```

```bash
curl --fail-with-body -sS -H 'Content-Type: application/json' \
  --data-binary @.local/question.json http://127.0.0.1:8000/chat
```

Change only `known_at` to `2026-11-20T00:00:00Z` and repeat. Then change only `valid_at` to `2026-03-01T00:00:00Z`. Find `eachOccurrenceLimit` in the citations and compare both the values and the quotes. Offline chat presents an evidence view for the scoped submission. For each date pair, also call `GET /knowledge/insurance/submissions/submission-001/facts` with the same `valid_at` and `known_at`. Compare the fact value and evidence to the chat citation. The expected sequence is USD 2 million, USD 3 million and USD 2 million. If the fact is correct and the citation differs, inspect answer assembly. If the fact already differs, inspect the candidate review and stored time intervals.

For MCP, run `ontology-fusion-mcp --data .local/demo --transport streamable-http --port 8001` and connect to `http://127.0.0.1:8001/mcp`. Inspect `get_ontology`, `query_facts`, `ask_knowledge` and `submit_feedback`.

## 3. Make a small implementation change

1. Choose a field or source mapping. Record the expected value, supporting quote, business date and knowledge date. Find its implementation and focused test in the [feature map](FEATURE_CATALOG.md).
2. For a vocabulary change, use the table or Markdown discovery API, pass the response to `generate` and submit its `ontology_ttl` and `profile` to `validate`. Inspect the candidate digest, extraction schema, SHACL and conflicts. For a proposed release, follow the [steward review procedure](API_WORKFLOW.md).
3. Run the focused regression and repeat the HTTP request. Check the response code, allowed scope, returned fact and evidence. For an operation that requires approval, verify the stored state before and after the decision. Repeat a successful request where the operation promises idempotency and compare the result.
4. Re-run the API evaluation into a new report path after the edit. Compare the same case under the same mode. Inspect every failure or skip, then run `python scripts/verify.py --output .local/verification` for the repository gate. The [evaluation guide](evals/API_EVALUATION.md) explains which checks need a real tenant.

## 4. Move the same submission to PostgreSQL

Set `FUSION_TEST_POSTGRES_DSN` for a disposable PostgreSQL database dedicated to the rehearsal. The graph integration tests create and remove test schemas. Before running the canonical backend test, apply `sql/002_postgresql_canonical_facts.sql` to the disposable database and use a role that can create test schemas and roles. See [PostgreSQL setup](POSTGRESQL_ONLY.md) for application schema and roles.

```bash
python scripts/demo_postgres_graph.py --acknowledge-test-database --output .local/postgres-graph-demo
python -m pytest -q tests/test_postgres_graph.py tests/test_postgres_backend.py
```

Inspect the resulting report, snapshots and neighborhood. The projector rebuilds from canonical history, validates the new generation, and activates it in the same transaction. Queries bind scope and both time coordinates. The local chatbot reads the canonical fact store. The configured PostgreSQL runtime also supports scoped graph HTTP and MCP reads and explicit graph traversal in chat.

Advance to [live acceptance](LIVE_ACCEPTANCE.md) when you have tenant credentials and the existing resources. Keep the same submission so source, mapping, identity, and delivery failures are easy to isolate.
