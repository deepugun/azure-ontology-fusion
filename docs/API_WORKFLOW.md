# Use the ontology API through APIM

To change an operation, start with its request, approval or read outcome, and failure case. Follow the contract design and regression loop before publishing it. [Change the API contract](API_DESIGN.md)

Set `API` to the HTTPS gateway URL ending in `/ontology-fusion/v1`, and `KB` to the authorized knowledge base. Use Bash, curl and jq. Set `STEWARD_HEADER` to a protected file containing an Authorization bearer header for an Entra principal with `Ontology.Steward` and access to that knowledge base. Use a working directory appropriate for the sensitivity of the source data. All paths below are relative to the gateway URL. [Request and response schemas](../deploy/apim/openapi.json)

## 1. Discover, generate and validate

Set `SOURCE_MD` to a Markdown source. This helper sends JSON to the gateway and writes its JSON response to standard output.

```bash
set -euo pipefail
umask 077
post() {
  curl --fail-with-body --silent --show-error -H "@$STEWARD_HEADER" \
    -H 'Content-Type: application/json' --data-binary "@$2" "$API/ontology/$KB/$1"
}
jq -n --rawfile text "$SOURCE_MD" '{sources:[{source_id:"source-1",markdown:$text}]}' > sources.json
post discover sources.json > discovery.json
jq '{coverage, conflicts, extensions}' discovery.json
```

Inspect source evidence and resolve conflicts. For a table, send `{csv, namespace, class_name}` to `discover-table`. For an exported Fabric vocabulary, `reconcile` accepts `{corpus_ttl, fabric_ttl}`. Each discovery route returns a JSON document accepted by `generate`. Supply a reviewed `profile` in the generation request when changing extraction mappings. The default extends the serving vocabulary and reuses its profile.

```bash
jq '{discovery:.}' discovery.json > generate-request.json
post generate generate-request.json > draft.json
jq -e '.generation.conflicts == [] and .profile != null' draft.json
jq '{ontology_ttl,profile}' draft.json > validate-request.json
post validate validate-request.json > validation.json
jq '{draft_sha256}' draft.json > draft-reference.json
post review-change draft-reference.json > review.json
```

## 2. Inspect, verify and approve

Inspect `validation.json` for shapes and extraction schema and `review.json` for vocabulary changes, quality findings, unsupported semantics and derivations. Download the full witness with `GET /ontology/{knowledge_base}/drafts/{draft_sha256}/reviews/{change_review_sha256}`. Record the reviewed candidate and change-review digests in the approval record.

```bash
jq '{draft_sha256,change_review_sha256}' review.json > verification-request.json
post verify-change verification-request.json > verified.json
jq -e '.verified == true' verified.json
```

Once the steward approves the exact digests, set `RATIONALE` to their recorded reason and issue the release request.

```bash
jq --arg rationale "$RATIONALE" '{draft_sha256,approval:{candidate_sha256,
  change_review_sha256,decision:"approve",rationale:$rationale}}' verified.json > approval.json
post release approval.json > release.json
```

The release response contains the five approved files and their archive key. The same release can be retrieved later with `GET /ontology/{knowledge_base}/releases/{candidate_sha256}` by an authorized reader. To promote it, write the five fixed filenames to a new directory and use it as `APPROVED_RELEASE` in the deployment guide. Check the candidate revision digest before routing traffic. [Deployment and rollback](AZURE_DEPLOYMENT.md)

```bash
mkdir "$APPROVED_RELEASE"
for name in ontology.ttl profile.json shapes.ttl extraction.schema.json manifest.json; do
  jq -erj --arg name "$name" '.files[$name]' release.json > "$APPROVED_RELEASE/$name"
done
```

## 3. Use the serving release

| Task | REST operation | Required role |
| --- | --- | --- |
| Get the active profile summary or full vocabulary | `GET /ontology/{kb}` or `GET /ontology/{kb}/bundle` | Knowledge.Read |
| Ingest a source | `PUT /knowledge/{kb}/submissions/{id}/documents/{document_id}` with source bytes | Knowledge.Ingest |
| Inspect and decide on a staged fact candidate | `GET` or `POST /knowledge/{kb}/submissions/{id}/reviews/{run_id}` | Knowledge.Read for GET, Fact.Approver for POST |
| Read facts at a business and recorded time | `GET /knowledge/{kb}/submissions/{id}/facts?valid_at=…&known_at=…` | Knowledge.Read |
| Query graph snapshots, neighbors or export RDF | `GET …/graph/snapshot`, `GET …/graph/neighbors`, `POST …/graph/export` | Knowledge.Read |
| Rebuild the scoped PostgreSQL graph | `POST …/graph/rebuild` | Knowledge.Ingest |
| Stage a captured Fabric snapshot or read the configured view | `POST …/fabric` or `POST …/fabric/read` | Knowledge.Ingest |
| Ask a question or submit answer-linked feedback | `POST /chat` or `POST /feedback` | Knowledge.Read |

Each request also requires a grant for the knowledge base. Chat can include Work, Fabric and Foundry IQ with their request flags. Web IQ takes a separate public query. Each selected downstream service enforces its own access. Agent clients can use MCP through its gateway route. [Agent connection and discovery](APIM_MCP.md)

For example, set `READ_HEADER` to a reader’s authorization header file, `SUBMISSION` to its submission ID, and `VALID_AT` and `KNOWN_AT` to ISO timestamps with time zones. The first call reads the facts valid at one time as known at the other. The second adds Work IQ evidence when that integration is configured and the caller has delegated access.

```bash
curl --fail-with-body --silent --show-error -H "@$READ_HEADER" --get \
  --data-urlencode "valid_at=$VALID_AT" --data-urlencode "known_at=$KNOWN_AT" \
  "$API/knowledge/$KB/submissions/$SUBMISSION/facts"
jq -n --arg kb "$KB" --arg id "$SUBMISSION" --arg valid "$VALID_AT" --arg known "$KNOWN_AT" \
  '{knowledge_base:$kb,submission_id:$id,valid_at:$valid,known_at:$known,
    question:"What evidence supports the coverage limit?",include_work_iq:true}' > question.json
curl --fail-with-body --silent --show-error -H "@$READ_HEADER" \
  -H 'Content-Type: application/json' --data-binary @question.json "$API/chat"
```

Some discovery, ingestion and verification calls complete model or storage work before returning. Size inputs to fit the gateway and Container Apps request timeouts. After a timeout during publication, retrieve the candidate’s release by digest to check its status before retrying an approval.

The optional Fabric SQL read requires the configured source view, a reviewed mapping available at `FUSION_FABRIC_BINDINGS_FILE`, and Microsoft ODBC Driver 18 in the runtime image. The base image includes the ODBC driver manager. The first policy identity must already be approved in the requested submission at the supplied business time. Use the captured snapshot staging operation for the initial review. [PostgreSQL and Fabric configuration](../.env.example)

Analyzer provisioning, database migrations, queue consumption, revision promotion and rollback remain operator tasks. The first serving release must already exist before starting the live backend. [Bootstrap and release tooling](ONTOLOGY_CHANGE_REVIEW.md)
