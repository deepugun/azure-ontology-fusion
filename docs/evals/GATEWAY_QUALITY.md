# Score chat quality on a deployed gateway

## 1. Establish the expected result

Choose a synthetic submission the data owner has approved for evaluation. Use the candidate revision’s APIM route and a reader with access to that knowledge base. Record the model deployment, revision or image digest and expected active ontology digest in the release record. Obtain the expected digest from the approved manifest. The runner checks it against the gateway before sending questions.

Read the original synthetic source and the approved fact history. Choose a business time and a knowledge time at which the fact was visible. Copy the full supporting quote exactly as recorded, the property IRI and acceptable answer wording. Establish these labels independently of the model answer. Use a second case with a different knowledge time to test an endorsement or correction.

## 2. Prepare the case file

The following shell command builds one case for the repository’s supplied insurance submission. Set `KB`, `SUBMISSION`, `EXPECTED_ONTOLOGY_SHA256`, `VALID_AT` and `KNOWN_AT` from the release record. Choose dates for which the reviewed initial coverage limit was USD 2 million. A fresh tenant ingestion has its own recording time. The runner accepts 1–25 cases with unique IDs per file.

```bash
jq -n --arg kb "$KB" --arg submission "$SUBMISSION" --arg sha "$EXPECTED_ONTOLOGY_SHA256" \
  --arg valid "$VALID_AT" --arg known "$KNOWN_AT" '{
    knowledge_base:$kb, submission_id:$submission, ontology_sha256:$sha,
    cases:[{
      case_id:"GW-001", question:"What was the each occurrence limit in USD?",
      valid_at:$valid, known_at:$known,
      expected_predicate:"https://example.org/insurance/EachOccurrenceLimit",
      expected_quote:"Each Occurrence Limit: $2,000,000 USD",
      answer_variants:["$2,000,000","USD 2 million","2 million USD"],
      unexpected_variants:["$3,000,000","USD 3 million"]
    }]
  }' > reviewed-cases.json
```

Use narrow variants that include the relevant amount and unit. Require only relevant wording in the optional `unexpected_variants` list. Review ambiguous answers separately.

## 3. Run through APIM

Set `GATEWAY` to your trusted gateway’s HTTPS base URL ending in `/ontology-fusion/v1`. Supply a short-lived reader access token for the API audience in the environment variable `ENTRA_API_BEARER_TOKEN`. Run once for each candidate revision using a fresh report path.

```bash
python scripts/evaluate_api.py --gateway "$GATEWAY" --cases reviewed-cases.json \
  --output .local/evals/gateway-quality.json
jq '{status, dataset_sha256, suites: [.suites[] | {suite, passed, total, cases}]}' \
  .local/evals/gateway-quality.json
```

The runner performs one ontology read, followed by one ordinary `POST /chat` per case. A preflight failure stops model calls. Requests use the supplied KB, submission and dates. IQ sources are disabled for this suite. Each chat call can incur inference charges and create its normal answer receipt and telemetry.

## 4. Interpret the result

A case passes when the response identifies Azure OpenAI synthesis, the reviewed ontology digest and both expected times. The answer must cite a document record with the expected predicate and exact source quote. A sentence containing an accepted answer variant must reference that record, all citation IDs must resolve, and configured unexpected variants must be absent. Matching is case-insensitive for answer wording and case-sensitive for the source quote.

These are deterministic checks of selected values and citations. A domain reviewer still evaluates negation, unsupported extra claims, equivalent wording missing from the labels and broader question coverage. Retain the exit code, case-file digest and report with the deployment identifiers. Investigate the individual failure before changing labels or approving the release. [Release decision and human assessment](API_EVALUATION.md)
