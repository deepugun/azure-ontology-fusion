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

Authorization for these operations follows the existing tenant, knowledge-base and submission boundaries. The policy answer identifies the **serving** release by digest. Its historical fact citations carry the version label stored with each fact. Continue to section 5 to restrict document visibility and retain an assessment for historical replay.

## 5. Review a submission, assess it and reproduce the decision

Start with the active ontology, a staged document and its upload receipt. Use the same APIM gateway and Entra roles as in section 3. Keep the response from each step so you can supply the exact IDs to the next one. Paths starting with `/knowledge` are relative to the gateway's REST base. Shorter paths below are relative to the submission. The browser exposes policy questions, timelines, citation checks and the review stages at the gateway's `/#policy-workbench`. [Workbench guide](features/f009-chatbot-and-source-aware-retrieval.md)

1. **Establish who can see the documents.** Where access differs by source, deploy the trusted visibility policy before admitting readers. A reader with an individual document grant can verify a pinned original citation. Mixed-source searches, workflow events, decisions and chat require submission access and every listed document grant. Repeat the check with a revoked reader. [Configure and test the policy](DOCUMENT_VISIBILITY.md)
2. **Check what arrived.** Send `POST /package/check` with the checklist below. Inspect the outcome and every item. A missing receipt leaves a document unverified. A verified file can still have a blocked extraction or a missing required field. The outcome applies only to the submitted checklist. For two competing runs, send `POST /claim-comparisons` with `left` and `right` pins and a `valid_at` timestamp. Read the full slot, original values and fact indices for each disagreement. Only a subsequent approval changes the facts.

   ```json
   {"checklist":[{"document_id":"application","receipt":{"run_id":"<run-id>","candidate_sha256":"<candidate-digest>"},"required_fields":[{"predicate":"https://example.org/insurance/EachOccurrenceLimit"}]},{"document_id":"endorsement"}]}
   ```

3. **Track review.** Read `GET /workflow` for the current version and the stages available to your identity. An ingester posts `/workflow/transitions` with `stage: "in_review"`, the current `expected_version`, a new `command_id`, a rationale and the two candidate pins. An approver can request changes. The ingester can submit an updated candidate and begin review again. To complete review, the approver first commits the exact candidate using `POST /reviews/{run_id}`, then requests `review_complete`. Repeat the same command after a lost response. On a conflicting transition reread the workflow before deciding again. Retain the event hash and revision to check against `GET /workflow/reconciliation`. An unpinned reconciliation verifies the observed prefix. A separately retained tip helps detect a missing tail. To assess timing, call `GET /workflow/review-timing?review_hours=24&known_at=2026-11-23T12:00:00Z` with your chosen duration and timezone-aware cutoff. The clock starts on the latest visible entry into review and stops on a request for changes or completion. Resubmission starts a new clock. At the exact deadline an open review is `due_now` and a closed review is `closed_on_time`. The result cites immutable event hashes and uses elapsed UTC hours. The caller supplies the hypothetical window on every request. Fractional hours such as `1.5` are accepted when the duration resolves to a whole number of microseconds.

   For a multi-step review, a reader holding the required transition roles can send a JSON plan to `POST /workflow/plans/compile`. Supply `expected_version`, the tip’s `expected_event_sha256` (null at version zero), and 1–16 ordered `steps` with `stage`, `run_id`, `candidate_sha256` and `rationale`. The compiler returns individual POST bodies with stable command IDs and lists any outstanding fact-approval or commit-receipt requirements. Submit each saved body to the returned transition path after its prerequisites are satisfied. Retry the identical body as the original caller after a lost response. If a different command won the preceding revision, read the new tip and compile the remaining steps again.
4. **Find approved evidence.** Send `POST /evidence/search` with `query`, both times and an optional `root_subject` IRI. With a root, search covers that entity and one approved relationship in either direction. Results identify the literal fact, matching terms and the connecting edge when used. Search ranks by number of matching query terms, matches to the profile field name and proximity to the root. The result describes the serving profile and returns up to ten matches. The database rejects a candidate set larger than 200 versions or 512 KiB, and the API rejects a profile over its predicate budget. [Search implementation](../src/ontology_fusion/evidence_search.py)
5. **Publish an organizational threshold.** Obtain the approved policy reference, version, USD each-occurrence minimum and effective interval from the domain owner. As an ontology steward, post that definition to `/knowledge/{kb}/guidelines/gl-minimum-limit/preview`. Inspect the normalized definition. Send it to `/knowledge/{kb}/guidelines/gl-minimum-limit/releases` with `expected_definition_sha256` and your approval rationale. Keep the returned `guideline_sha256`. Each named policy edition binds one definition. Callers select a specific published release.

   ```json
   {"policy_reference":"<approved-internal-policy-reference>","policy_version":"<edition>","minimum_usd":"2500000.00","valid_from":"2026-07-01T00:00:00Z","valid_to":"2027-07-01T00:00:00Z"}
   ```

6. **Assess and attest.** With `Knowledge.Read`, send both times to `POST /assessments/gl-guidelines/{guideline_sha256}`. Use a recording cutoff at or after the steward's actual approval. Verify the approved policy identity, coverage relationship, coverage type, currency and limit. Missing or incompatible evidence causes abstention. A caller with both `Knowledge.Read` and `Fact.Approver` can submit `POST /decisions/gl-minimum-limit` with both times, the minimum, the guideline digest, `expected_rule_sha256`, `expected_basis_sha256` and a rationale. Retain `decision_sha256`. The attestation records that assessment and its evidence. Issuing coverage or executing an underwriting action needs a separate business process.
7. **Withdraw a fact when the evidence warrants it.** With `Knowledge.Ingest`, post the exact canonical `version_id` and a reason to `/retractions`. An optional `valid_from` and `valid_to` restrict the withdrawal to part of its business interval. A fact approver reads `GET /retractions/{proposal_sha256}` and posts `candidate_sha256` set to that proposal digest, `decision` and `rationale` to `/retractions/{proposal_sha256}/review`. A stale revision requires a fresh proposal. Approval updates HorizonDB and its outbox together. Re-query as of before and after the recorded withdrawal and check for loss of the fact only inside the approved interval.
8. **Replay the original decision.** A reader posts `/decisions/gl-minimum-limit/{decision_sha256}/replay` with no body. Inspect the verified receipt and its original evidence. A mismatch returns a conflict. A replay neither reopens the review nor writes a new assessment. [Executable cross-feature checks](../src/ontology_fusion/review_evals.py)
9. **Retire a superseded guideline edition.** Callers select an explicit release digest for each assessment. When a replacement takes effect, an ontology steward retires the superseded digest by posting `{"rationale":"<reason for retirement>"}` to `/knowledge/{kb}/guidelines/gl-minimum-limit/releases/{guideline_sha256}/withdraw`. Keep the withdrawal digest and server-recorded `withdrawn_at`. A reader can retrieve the receipt with `GET /knowledge/{kb}/guidelines/gl-minimum-limit/releases/{guideline_sha256}/withdrawal`. A recorded-time cutoff before withdrawal permits historical evaluation and replay. At or after withdrawal, evaluation returns HTTP 409. New attestations also check the edition’s authority at approval time. [Withdrawal and historical replay tests](../tests/test_guideline_decisions.py)

10. **Compare an assumed limit with an approved guideline.** With `Knowledge.Read`, send `POST /scenarios/gl-guidelines/{guideline_sha256}` under the submission path. Supply the same `valid_at` and `known_at` used for the baseline and a decimal string such as `"assumed_each_occurrence_usd":"2500000.01"`. After a withdrawal, use the earlier recorded cutoff from step 6 for a historical scenario. An unknown digest returns HTTP 404. A guideline outside its effective interval, awaiting approval at the cutoff or already withdrawn at that cutoff returns HTTP 409. The response pairs the observed amount and approved fact version IDs with the hypothetical outcome and signed dollar change. An unavailable baseline produces an abstention with its reason. The calculation creates no approval receipt. [Scenario tests](../tests/test_policy_scenario.py)

11. **Review a recurring assessment method.** Select two or more approved decisions for the submission whose limit evidence comes from distinct source locations. Preview the pinned decision hashes, inspect the original rule authority and outcome counts, then have an authorized steward accept or reject that exact candidate. Retain the immutable pattern review digest as a reference for future reviews. [Pattern review procedure](GL_REASONING_PATTERNS.md)
