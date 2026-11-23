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

## 4. Verify evidence and compare a policy over time

Use an Entra caller with `Knowledge.Read` in the target knowledge base. The paths below are relative to the submission's APIM path, `/ontology-fusion/v1/knowledge/{knowledge_base}/submissions/{submission_id}`. Use the UTC business time (`valid_at`) and the UTC time at which information was known (`known_at`). The sample amounts below apply to the reviewed synthetic submission.

1. **Inspect the source.** Read the original extraction candidate at `GET /reviews/{run_id}`. Choose a fact and one document evidence entry from its zero-based arrays. Send `GET /reviews/{run_id}/evidence/{fact_index}/{evidence_index}?candidate_sha256={digest}&context_chars=80`. A successful response identifies the archived Markdown hash, half-open Unicode offsets, exact quote and bounded surrounding text. A changed digest or mismatched artifact fails verification. Fabric and correction runs have their own evidence formats.
2. **Ask about the approved policy.** Send `POST /policy-questions` with the JSON below. Read `state` before using `value`. Supported questions cover policy number, named insured, coverage type, start and expiry dates, currency, each-occurrence limit and aggregate limit. For a connected field the citations identify the policy, the approved relationship and the supporting fact. A request outside that vocabulary returns `unsupported`. Missing evidence or an ambiguous choice produces its own state.
3. **Follow the change.** Take the subject IRI from the answer citation's slot. Send it as an encoded `subject` query parameter to `GET /entities/timeline` with `known_at`. To compare two snapshots, use `GET /entities/changes` with `subject`, `before_valid_at`, `before_known_at`, `after_valid_at` and `after_known_at`. An optional predicate IRI narrows the selection. A change identifies the before/after versions, evidence and changed fields. Over-budget queries return 422 so that an incomplete result cannot look like a deletion.
4. **Check a hypothetical minimum.** Send `POST /assessments/gl-minimum-limit` with the same two times and `"minimum_usd": "2500000.00"`. Rule version 2 binds the policy identity and its coverage relationship to the GL type, currency and each-occurrence limit. It compares that approved USD amount with the supplied minimum using an inclusive decimal comparison. Inspect the outcome, evidence, rule digest and basis digest. After the fixture endorsement is approved, the historical $2 million fails this threshold and the revised $3 million meets it. The response describes a caller's what-if comparison. An underwriting decision still needs its own rule authority and review.

```json
{
  "question": "What is the each occurrence limit?",
  "valid_at": "2026-08-01T00:00:00Z",
  "known_at": "2026-11-20T00:00:00Z"
}
```

Authorization for these operations follows the existing tenant, knowledge-base and submission boundaries. The policy answer identifies the **serving** release by digest. Its historical fact citations carry the version label stored with each fact. Independent document-level entitlements and a durable decision ledger are tracked in the [feature comparison](NEBULA_COMPARISON.md).
