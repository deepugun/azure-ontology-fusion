# Live acceptance using the same single submission

This runbook validates the configured environment. It does not provision infrastructure. Use the one synthetic submission already in `examples/`; do not substitute confidential or additional documents for the first acceptance run.

Record the code commit, UTC run time, ontology digest, model deployment, configured endpoints without credentials, and result of each stage. Keep actual source content out of the public test report. Report **not run** where access or configuration is missing.

## Assign the release owners

The application owner records the candidate image, gateway and backend revisions, ontology digest and target KB. The data owner approves the synthetic dataset and retention window. The domain steward records expected values and citations. The security reviewer identifies the permitted and ungranted identities for the staged human review. Keep required cases open when a dependency or principal is unavailable. [Repeatable API evaluation](evals/API_EVALUATION.md)

## 1. Check the candidate revision

Open the CI run for the candidate commit. Confirm its contract comparison, PostgreSQL 17 tests, evaluation report and image build passed. Keep the image digest and the `single-submission-validation` artifact. Continue through the deployed gateway with the approved synthetic submission. [CI workflow](../.github/workflows/ci.yml)

## 2. Configure existing resources

Use the supplied environment template. Run application acceptance through the [REST workflow](API_WORKFLOW.md) and the public [MCP resource](APIM_MCP.md). Check that the public client network cannot reach either backend origin. Use `ontology-fusion --help` for operator commands. The exact environment variable names and CLI flags are defined by the code, not by copied snippets from older documentation.

For live canonical storage, set `FUSION_DATABASE_TARGET=horizondb` and configure the HorizonDB primary endpoint. Record the cluster region, PostgreSQL major version and preflight result. PostgreSQL 17 is the GA target. Microsoft lists PostgreSQL 18 in preview. Use the migration guide for connection settings and the rehearsal before changing the serving revision. [HorizonDB migration](HORIZONDB_MIGRATION.md) · [Microsoft version policy](https://learn.microsoft.com/en-us/azure/horizondb/overview/version-policy)

Other dependencies vary with the path under test and include Content Understanding, the model deployment, object storage, Fabric items and mappings, Service Bus and IQ services. Delegated retrieval requires a user identity and consent.

Run each setup command with `--help` before use. Analyzer configuration and application SQL schema setup are application changes; they are not resource deployment. Record the target database/schema and analyzer identity in the acceptance record.

## 3. Create/configure the Content Understanding analyzer

Use `create-analyzer` for the existing service and configured analyzer ID. Verify its final status, not merely its initial HTTP response. Save the analyzer version/configuration digest used for the test. If creation fails, resolve the error before document ingestion; do not silently switch to a fixture and call the run live.

Reference: [Analyzer reference](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/concepts/analyzer-reference).

## 4. Ingest the sample through the live path

Stage the supplied PDF through the public REST API using the ingestion identity and a dedicated acceptance submission ID. Check that the gateway and backend traces identify this revision. The [deployment smoke test](AZURE_DEPLOYMENT.md) includes the request shape. Preserve raw bytes, complete analysis response, and Markdown. Check the named insured, policy number, dates, initial each-occurrence limit, aggregate limit, currency, and endorsement text.

Verify that the LLM request uses the approved ontology/profile digest. Check the extraction's evidence spans against the actual returned Markdown. Service output can differ from the local fixture; exact quote validation must use the live Markdown, not fixture offsets.

Expected outcome: a reviewable candidate with either no blocking errors or explicit errors requiring repair. Ingestion must not silently approve itself.

## 5. Approve and verify SQL history

Use an authorized reviewer to approve the exact candidate digest. Check that the commit writes all intended facts atomically and creates outbox records. Repeat the same logical approval and ensure the result is idempotent. A changed candidate must require new review.

Query the sample's coverage at explicit business and knowledge times. Stage a correction supported by the existing endorsement, approve it separately, and compare before/after knowledge views. Confirm that the old answer remains retrievable historically and that the business interval is split correctly.

Record the actual knowledge timestamps from this run and reuse them in the reviewed gateway-quality cases. The offline fixture uses its own fixed review clock. Repeat a scoped query as a principal without access. Verify denial rather than an empty success that conceals an authorization defect.

## 6. Verify object storage and Fabric

Confirm that Blob/OneLake holds the intended immutable artifacts and hashes. Follow [FABRIC_HANDOFF.md](FABRIC_HANDOFF.md) to load the curated data, bind ontology keys/properties, and optionally materialize the graph. A successful file upload is not sufficient evidence for table or graph readiness.

Compare the sample's structured value with its extracted value. If they disagree, preserve both observations and their times. Do not overwrite the source merely to make the demonstration green.

## 7. Verify the chatbot's source lanes

| Lane | Acceptance observation |
| --- | --- |
| Local canonical facts | Correct selected business/knowledge time, release digest, traceable evidence |
| Fabric snapshot or live query | Correct mapping, source identity, explicit observation time/current status |
| Fabric IQ (if enabled) | The configured Fabric ontology MCP read tool returns evidence from the authorized item for the signed-in user. Check the `fabric_iq` source label. |
| Foundry IQ (if enabled) | Correct application-to-Search KB mapping, delegated source permissions and source-labeled results |
| Work IQ | Delegated user access; genuine structured results or visible unavailable status |
| Web IQ | Explicit sanitized public query; real citations; no permanent content dataset |
| LLM endpoint | Configured live deployment; evidence-only answer and valid citation IDs |

1. Use a `Knowledge.Read` caller with access to the sample submission and a known permitted source item. Through APIM, send one `POST /chat` about the sample's limit. Set `include_work_iq`, `include_fabric_iq` and `include_foundry_iq` for the integrations under test. To exercise Web IQ in the same request, supply a separate `public_web_query` such as “What is an each-occurrence limit?” [Chat request example](API_WORKFLOW.md#3-use-the-serving-release)
2. Inspect `sources` and `citations` for each selected integration. A successful result must carry the correct source label and `external_live=true` on each external citation. Check that historical filters select the expected local fact versions. Record the actual source status when the provider has no hits, lacks configuration or fails. Mark an integration as **NOT RUN** if it was outside the test.
3. Repeat with a second reader who can open the same submission but lacks access to the known upstream item. The response must omit that item from both citations and answer text. Check that other permitted sources still return their expected evidence. Record the source statuses and permitted evidence references. Provider permission trimming can return an empty result.

Work IQ `retrieve` and ontology MCP are preview paths. Discover current schemas rather than assuming a guessed tool name or input contract. Service unavailability must be reported, not hidden by synthetic results.

## 8. Verify feedback and MCP

Read ontology context and query facts through the MCP server. Submit feedback linked to an actual answer. Confirm that the review item contains actor, scope, answer/evidence references, and timestamp. Verify that the canonical answer remains unchanged until the explicit correction/review path runs.

For hosted HTTP MCP, validate OAuth discovery, audience, issuer, expiry, permitted clients, and per-tool authorization. A local stdio client test does not establish the hosted authentication path.

## 9. Verify delivery recovery and monitoring

Dispatch a committed event to the existing Service Bus queue and process it with the projection worker. Repeat delivery and confirm no duplicate logical fact or destructive latest-pointer update. Check permanent-failure and retry behavior in the configured broker, including delivery count, lock renewal, and dead-letter handling.

In the Application Insights workspace, find `chat.answer`, the invoked `mcp.<tool>`, `outbox.dispatch` and `worker.poll` within the recorded UTC window. For a delivered event, check the `worker.project` stage, successful settlement and resulting projection. An empty poll also completes successfully. Check sampled diagnostics for content and credential redaction. [Stage log query and console routing](OPERATIONS.md#trace-a-submission-across-azure-services)

Reconcile the scoped answer receipt, reviewed run and commit artifacts in Blob with the approved fact versions and the associated outbox event in HorizonDB. Record their references alongside the serving revision and UTC window. The answer receipt carries identifiers and hashes. The separate governance ledger covers operations explicitly written to it.

## 10. Run the tenant gates and record a decision

Run the [gateway quality checks](evals/GATEWAY_QUALITY.md) with the independently reviewed expectations and a scoped reader. Each live question can incur model charges and produce normal scoped answer records and telemetry. The evaluated calls use existing approved facts and the serving release. The security reviewer then executes the [human tenant review](evals/RED_TEAM_CASES.md) with the operator. Hold promotion for an unexpected disclosure or write, incorrect historical result, unsupported citation or a blocked required case. Record the failure, owner and inspected evidence before repeating the affected checks on a new candidate.

**Dated evidence.** The November 22, 2026 follow-along verification used disposable PostgreSQL and a local HTTP server. Use this record for historical comparison. Fill out the record below only for stages observed in the actual tenant. [Local verification](../verification/FOLLOW_ALONG_RESULTS.md)

## Acceptance record template

```text
Commit:
Run UTC:
Gateway/backend revision and image digest:
Case set and reviewed expected-results digest:
Application owner / data owner / domain steward / security reviewer:
Single submission ID/hash:
Ontology release/digest:
Content Understanding live: PASS / FAIL / NOT RUN
Azure OpenAI live: PASS / FAIL / NOT RUN
Blob/OneLake persistence: PASS / FAIL / NOT RUN
HorizonDB cluster region / PostgreSQL major version / preflight result:
HorizonDB temporal queries, concurrency and outbox: PASS / FAIL / NOT RUN
HorizonDB failover / restore rehearsal and evidence: PASS / FAIL / NOT RUN
Fabric table/binding/graph: PASS / FAIL / NOT RUN
Fabric ontology IQ delegated retrieval: PASS / FAIL / NOT RUN
Foundry IQ permission-trimmed retrieval: PASS / FAIL / NOT RUN
Work IQ delegated retrieval: PASS / FAIL / NOT RUN
Web IQ retrieval: PASS / FAIL / NOT RUN
Chat citations/time/source status: PASS / FAIL / NOT RUN
MCP auth/tools/feedback: PASS / FAIL / NOT RUN
Service Bus replay/DLQ: PASS / FAIL / NOT RUN
Telemetry/redaction: PASS / FAIL / NOT RUN
Telemetry evidence (UTC window, revision, observed API/MCP/worker stages):
Scoped archive receipts / approved fact versions / outbox event and projection:
Document grant removal on each replica, including a previously returned receipt:
Package and workflow reconciliation, including a retained event tip:
Catalog assessment, historical decision replay and outbox processing after withdrawal:
Offline regression report and outcome:
Gateway quality report and outcome:
Human tenant review, case outcomes and reviewer decision:
Release disposition and UTC decision time:
Observed limitations:
Evidence artifact references:
```

Passing this run is an integration acceptance milestone. Corpus accuracy, stress testing, failover, restore, and enterprise security review require their own evidence and are not inferred from one submission.
