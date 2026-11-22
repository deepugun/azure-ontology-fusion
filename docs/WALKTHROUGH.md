# Follow one submission

For the contributor replay, install the project as described in the [README](../README.md), then run `ontology-fusion demo --output .local/demo` and `ontology-fusion --data .local/demo serve --port 8000`. Run commands from the repository root. Place global flags like `--data` and `--live` before the subcommand.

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

Change only `known_at` to `2026-11-20T00:00:00Z` and repeat. Then change only `valid_at` to `2026-03-01T00:00:00Z`. Find `eachOccurrenceLimit` in the citations and compare both the values and the quotes. Offline chat presents an evidence view for the scoped submission. For a terminal-only interface, use `ontology-fusion --data .local/demo chat --request .local/question.json`.

For MCP, run `ontology-fusion-mcp --data .local/demo --transport streamable-http --port 8001` and connect to `http://127.0.0.1:8001/mcp`. Inspect `get_ontology`, `query_facts`, `ask_knowledge` and `submit_feedback`.

## 3. Make a small implementation change

1. Choose a field or source mapping and write down the behavior you expect. Read [the feature map](FEATURE_CATALOG.md) to find the relevant code and test.
2. For a vocabulary or profile change, inspect the generated contracts first.

   ```bash
   ontology-fusion validate --ontology ontology/baseline --output .local/contracts
   ```
3. Run the focused test and the demo into a new directory. Compare the reviewed field, evidence span, historical queries and citations against the previous run.
4. Run `python scripts/verify.py --output .local/verification` before committing. Keep the old replay until you have compared the outputs.

## 4. Move the same submission to PostgreSQL

Set `FUSION_TEST_POSTGRES_DSN` for a disposable PostgreSQL database dedicated to the rehearsal. The graph integration tests create and remove test schemas. Before running the canonical backend test, apply `sql/002_postgresql_canonical_facts.sql` to the disposable database and use a role that can create test schemas and roles. See [PostgreSQL setup](POSTGRESQL_ONLY.md) for application schema and roles.

```bash
python scripts/demo_postgres_graph.py --acknowledge-test-database --output .local/postgres-graph-demo
python -m pytest -q tests/test_postgres_graph.py tests/test_postgres_backend.py
```

Inspect the resulting report, snapshots and neighborhood. The projector rebuilds from canonical history, validates the new generation, and activates it in the same transaction. Queries bind scope and both time coordinates. The local chatbot reads the canonical fact store. The configured PostgreSQL runtime also supports scoped graph HTTP and MCP reads and explicit graph traversal in chat.

Advance to [live acceptance](LIVE_ACCEPTANCE.md) when you have tenant credentials and the existing resources. Keep the same submission so source, mapping, identity, and delivery failures are easy to isolate.
