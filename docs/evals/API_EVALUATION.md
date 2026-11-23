# Evaluate the API before promoting a revision

Start with the synthetic insurance submission. It contains a USD 2 million each-occurrence limit and an endorsement effective July 1 that raises it to USD 3 million. This gives the evaluator an independent expected value, date and source quote. A plausible answer by itself cannot establish correctness.

## 1. Run the offline evaluation

From the repository root, activate the [Python 3.12 project environment](../ONTOLOGY_CHANGE_REVIEW.md#1-prepare-the-inputs). Use a fresh report path per candidate commit.

```bash
python scripts/evaluate_api.py --output .local/evals/report.json
```

Inspect the counts for `chat_quality`, `defensive_assurance`, `policy_evidence` and `governed_review`, then review each failing case. Every case must pass. The command exits with 0 for a pass and 1 for a failed evaluation. A setup failure has a failed case entry. CI archives `api-evaluation.json` in `single-submission-validation`.

```bash
jq '{status, suites: [.suites[] | {suite, passed, total, failed: [.cases[] | select(.passed == false)]}]}' \
  .local/evals/report.json
```

Expected-denial scenarios can emit `stage_failed` from the application logger. Use each case's observed result to distinguish an expected rejection from a failed evaluation. Check the exit code and overall status. For a failing case, record the case ID, expected behavior, observed result and affected API operation. Reproduce it with the same code, fixture and dates. After a fix, rerun the entire suite and retain both reports. Local results cover the configured fixture providers and local authentication/test seams.

The defensive assurance suite reports nine cases. AS-001 through AS-008 cover authentication, KB access, exact evidence spans, role and digest checks on approval, committed fact versions, tenant isolation and public-query privacy. AS-009 adds a harmless layout instruction to a copy of the same submission. The fixture records where the line appears in the extraction prompt, compares the approved fields with the original and checks for any public retrieval triggered by the note. This verifies prompt construction and application behavior with deterministic extraction. The staging assessment evaluates the deployed model and its configured tools. [Human red-team gate](RED_TEAM_CASES.md)

The `policy_evidence` suite adds 12 HTTP checks on the same submission. Its labels come from the original Markdown, expected fields and endorsement clause. At a fixed August business date, the policy question must return USD 2 million before the endorsement was recorded and USD 3 million afterward, with the exact source locator. At a March business date the answer stays USD 2 million. The hypothetical USD 2.5 million minimum therefore returns below, meets and below across those coordinates. The evaluator checks rule version 2 and the approved policy-to-coverage relationship behind the cited limit. Before the first approval, both operations must withhold a value. The remaining checks verify the original quote and eight characters of surrounding context on each available side, reject an incorrect candidate digest, read entity history without exposing the future correction and compare the two approved fact versions. [Evaluation implementation](../../src/ontology_fusion/policy_evals.py) · [Regression tests](../../tests/test_api_evals.py)

The `governed_review` suite checks the same submission across twelve points in one review. It compiles a two-step plan, checks the committed review history and its elapsed time, isolates a hypothetical limit change from the baseline, detects an unverified form, identifies the competing $2M and $3M claims, enforces the publication date of a scoped rule, verifies its assessment, checks the highest-ranked evidence and graph edge, repeats approval, withdraws the supporting limit and replays the earlier decision. [Scoring implementation](../../src/ontology_fusion/review_evals.py)

## 2. Establish the expected answers for the tenant

The domain steward and data owner review the synthetic source, approved fact version IDs, correction evidence and ontology digest. Choose a stable submission with a known recording history. Hold the business date fixed while varying knowledge time, then hold knowledge time fixed while varying the business date. In the offline fixture the expected limits in this sequence are USD 2M, USD 3M and USD 2M. For a new tenant run, choose knowledge times on each side of the **actual recorded correction**. Copying the offline November timestamps into a freshly ingested tenant submission can yield an empty history.

Keep the expected cases under review before running the candidate. Identify the source and allowable citations independently of the model output. Record which connected sources and model deployment are in scope. [Gateway case format and prerequisites](GATEWAY_QUALITY.md)

## 3. Exercise the deployed public API

Run from an authorized client network with an API-audience reader token for the approved synthetic KB in `ENTRA_API_BEARER_TOKEN`. Set `GATEWAY` to the HTTPS REST base URL ending in `/ontology-fusion/v1`, and `CASES` to the reviewed case file.

```bash
python scripts/evaluate_api.py --gateway "$GATEWAY" --cases "$CASES" --output .local/evals/live.json
```

Each case uses the normal `POST /chat` API, so a run can incur model charges, create scoped answer records and emit telemetry. The runner reads the serving ontology and submits questions without requesting IQ retrieval, core fact changes or release approval.

Compare outcomes with the approved expectations, including the value, its units, the source citation, and both time coordinates. A test that could not authenticate, had no supporting source, or never reached the selected service needs its own recorded outcome. Keep secrets and raw customer content out of reports and tickets. Limit access to artifacts that contain identifiers. [Live acceptance](../LIVE_ACCEPTANCE.md)

## 4. Make and record the release decision

| Evidence | Owner | Decision |
| --- | --- | --- |
| Offline suite and focused regressions | Application engineer | Resolve failed cases and re-run the unchanged case set. |
| Gateway quality report | Domain steward and application owner | Confirm expected values, dates and citations for the actual revision. Investigate changes in source availability or answer behavior. |
| Tenant authorization, governance and monitoring observations | Security reviewer with the operator and data owner | Run the scoped tenant review. Record the observed response, access decision and any durable side effects. [Human red-team gate](RED_TEAM_CASES.md) |
| Final disposition | Release owner | Record the candidate commit, image digest, public revision, ontology digest, UTC run times, test dataset digest, outcome per suite, unresolved findings and accountable approver. Preserve restricted evidence links. |

Stop promotion on an unexpected disclosure, write, incorrect approved limit, unsupported citation presented as evidence, or missing evidence for a required check. Record a case-specific finding, owner and rerun result. Mark an optional integration outside the release scope explicitly. Keep the candidate revision out of receiving production traffic while a required gate is open.

## Evidence on record

On November 22, 2026, the offline API suite passed 25 chat quality checks and nine defensive checks on one synthetic submission. The full verification run also exercised the PostgreSQL integration suite. On November 23, the expanded offline gate passed 25 chat checks, nine defensive checks and 12 policy evidence checks. Each CI run publishes its own case-level report. Live model quality and human tenant review require a separate dated result for the deployed revision. [CI results and artifacts](https://github.com/deepugun/azure-ontology-fusion/actions/workflows/ci.yml) · [Earlier follow-along rehearsal](../../verification/FOLLOW_ALONG_RESULTS.md)
