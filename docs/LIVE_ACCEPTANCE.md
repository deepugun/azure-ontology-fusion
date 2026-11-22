# Live acceptance using the same single submission

This runbook validates the configured environment. It does not provision infrastructure. Use the one synthetic submission already in `examples/`; do not substitute confidential or additional documents for the first acceptance run.

Record the code commit, UTC run time, ontology digest, model deployment, configured endpoints without credentials, and result of each stage. Keep actual source content out of the public test report. Report **not run** where access or configuration is missing.

## 1. Establish the local baseline

Run the installation and verification commands in the root README, then:

```bash
ontology-fusion demo --output .local/demo
ontology-fusion --data .local/demo serve --port 8000
```

The local demo uses explicit service substitutes. It should produce the sample's artifacts, reviewed facts, graph, historical/corrected views, and feedback scenario. Inspect the UI and distinguish `local_evidence` from `azure_openai` answer mode.

## 2. Configure existing resources

Use the supplied environment template and `ontology-fusion --help`. The exact environment variable names and CLI flags are defined by the code, not by copied snippets from older documentation.

Required dependencies vary by the path being tested: existing Content Understanding and model resources, object storage, PostgreSQL and psycopg, approved Fabric items/mappings, Service Bus, and optional IQ services. Delegated paths require a user identity and consent; an app-only token cannot stand in for the user.

Run each setup command with `--help` before use. Analyzer configuration and application SQL schema setup are application changes; they are not resource deployment. Record the target database/schema and analyzer identity in the acceptance record.

## 3. Create/configure the Content Understanding analyzer

Use `create-analyzer` for the existing service and configured analyzer ID. Verify its final status, not merely its initial HTTP response. Save the analyzer version/configuration digest used for the test. If creation fails, resolve the error before document ingestion; do not silently switch to a fixture and call the run live.

Reference: [Analyzer reference](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/concepts/analyzer-reference).

## 4. Ingest the sample through the live path

Run the documented `ingest` command against the supplied sample PDF. Preserve raw bytes, complete analysis response, and Markdown. Check the named insured, policy number, dates, initial each-occurrence limit, aggregate limit, currency, and endorsement text.

Verify that the LLM request uses the approved ontology/profile digest. Check the extraction's evidence spans against the actual returned Markdown. Service output can differ from the local fixture; exact quote validation must use the live Markdown, not fixture offsets.

Expected outcome: a reviewable candidate with either no blocking errors or explicit errors requiring repair. Ingestion must not silently approve itself.

## 5. Approve and verify SQL history

Use an authorized reviewer to approve the exact candidate digest. Check that the commit writes all intended facts atomically and creates outbox records. Repeat the same logical approval and ensure the result is idempotent. A changed candidate must require new review.

Query the sample's coverage at explicit business and knowledge times. Stage a correction supported by the existing endorsement, approve it separately, and compare before/after knowledge views. Confirm that the old answer remains retrievable historically and that the business interval is split correctly.

Repeat a scoped query as a principal without access. Verify denial rather than an empty success that conceals an authorization defect.

## 6. Verify object storage and Fabric

Confirm that Blob/OneLake holds the intended immutable artifacts and hashes. Follow [FABRIC_HANDOFF.md](FABRIC_HANDOFF.md) to load the curated data, bind ontology keys/properties, and optionally materialize the graph. A successful file upload is not sufficient evidence for table or graph readiness.

Compare the sample's structured value with its extracted value. If they disagree, preserve both observations and their times. Do not overwrite the source merely to make the demonstration green.

## 7. Verify the chatbot's source lanes

| Lane | Acceptance observation |
| --- | --- |
| Local canonical facts | Correct selected business/knowledge time, release digest, traceable evidence |
| Fabric snapshot or live query | Correct mapping, source identity, explicit observation time/current status |
| Work IQ | Delegated user access; genuine structured results or visible unavailable status |
| Web IQ | Explicit sanitized public query; real citations; no permanent content dataset |
| LLM endpoint | Configured live deployment; evidence-only answer and valid citation IDs |

Ask about the one sample's limit and policy identity. Separately ask a general terminology question for the public-web lane. A historical local query does not make a live Work IQ or Web IQ result historical; the answer must preserve that distinction.

Work IQ `retrieve` and ontology MCP are preview paths. Discover current schemas rather than assuming a guessed tool name or input contract. Service unavailability must be reported, not hidden by synthetic results.

## 8. Verify feedback and MCP

Read ontology context and query facts through the MCP server. Submit feedback linked to an actual answer. Confirm that the review item contains actor, scope, answer/evidence references, and timestamp. Verify that the canonical answer remains unchanged until the explicit correction/review path runs.

For hosted HTTP MCP, validate OAuth discovery, audience, issuer, expiry, permitted clients, and per-tool authorization. A local stdio client test does not establish the hosted authentication path.

## 9. Verify delivery recovery and monitoring

Dispatch a committed event to the existing Service Bus queue and process it with the projection worker. Repeat delivery and confirm no duplicate logical fact or destructive latest-pointer update. Check permanent-failure and retry behavior in the configured broker, including delivery count, lock renewal, and dead-letter handling.

Find the run in Azure Monitor. Confirm that diagnostics contain identifiers and status rather than tokens, raw prompts, source documents, or unrestricted result passages. Observe outbox/projection progress independently from ingestion success.

## Acceptance record template

```text
Commit:
Run UTC:
Single submission ID/hash:
Ontology release/digest:
Content Understanding live: PASS / FAIL / NOT RUN
Azure OpenAI live: PASS / FAIL / NOT RUN
Blob/OneLake persistence: PASS / FAIL / NOT RUN
PostgreSQL temporal/concurrency: PASS / FAIL / NOT RUN
Fabric table/binding/graph: PASS / FAIL / NOT RUN
Work IQ delegated retrieval: PASS / FAIL / NOT RUN
Web IQ retrieval: PASS / FAIL / NOT RUN
Chat citations/time/source status: PASS / FAIL / NOT RUN
MCP auth/tools/feedback: PASS / FAIL / NOT RUN
Service Bus replay/DLQ: PASS / FAIL / NOT RUN
Telemetry/redaction: PASS / FAIL / NOT RUN
Observed limitations:
Evidence artifact references:
```

Passing this run is an integration acceptance milestone. Corpus accuracy, stress testing, failover, restore, and enterprise security review require their own evidence and are not inferred from one submission.

## Verify retrieval and audit destinations

Use a synthetic submission and a caller authorized for the selected sources. Request Work IQ, Fabric IQ and Foundry IQ together, and supply a separate public query for Web IQ. Inspect each source status and cited evidence. Repeat with a restricted caller to check permission trimming. External results reflect retrieval time.

| Destination | Evidence to check |
| --- | --- |
| Application Insights | After an authenticated chat request, search transaction traces for `chat.answer` and application logs for `stage_completed`. For a queue poll, check `worker.poll`. Allow for exporter delay and sampling. Stage records carry operation names and error classes. Inspect the deployed configuration and redaction using synthetic input. |
| Azure Blob Storage | Locate the scoped run, review and commit artifacts and the answer record. The answer record contains identifiers and hashes. Check storage access and retention in the target account. |
| PostgreSQL | Verify the approved fact versions and corresponding transactional outbox entry. The separate governance ledger covers only callers that explicitly write to it. |

Container console log routing and retention depend on the Container Apps environment. Verify its Log Analytics or diagnostic settings separately. Microsoft Purview lineage export and independent immutable audit anchoring require separate integration.
