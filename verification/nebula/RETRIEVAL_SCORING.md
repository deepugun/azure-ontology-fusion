# Score ranked retrieval on the same labeled evidence

Use this procedure when authorized operators can export ranked results from both deployments. It compares evidence returned for the same document versions, queries, caller scopes and time coordinates. The report records each deployment revision and SHA-256 hashes of all three input files. [Scorer](../../scripts/score_retrieval.py) · [Scoring tests](../../tests/test_retrieval_scoring.py)

## 1. Freeze the holdout

Give one `dataset_id` to a fixed corpus, query set, grants snapshot and cross-product identifier mapping. Use stable evidence IDs at the same granularity in both exports, such as a versioned source passage. Give citations distinct IDs that bind document revision and locator. Preserve the original ranked positions when mapping product IDs. Keep source text, credentials and live access tokens out of the scoring files.

Have authorized reviewers label the cases independently of either product's rankings. For each query and scope, identify relevant evidence IDs and the correct citation IDs for each. Record forbidden evidence and citation IDs using the grant snapshot, including cases with no permitted relevant answer. A citation is correct only for a particular evidence item. Use `[]` when a category has no labels. Each case needs at least one relevance or forbidden label.

The following JSON illustrates the file format with placeholder IDs. Populate the files from the actual holdout and exports before measuring a deployment.

```json
{
  "dataset_id": "holdout-1",
  "cases": [{
    "query_id": "q1",
    "query": "What was the August occurrence limit?",
    "scope": {
      "tenant_id": "tenant-a", "knowledge_base": "insurance", "submission_id": "s1", "principal_id": "reader-a",
      "valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-10T00:00:00Z"
    },
    "relevant": [{"evidence_id": "limit-v1", "citation_ids": ["form-v1@p2"]}],
    "forbidden_evidence_ids": ["restricted-limit-v1"],
    "forbidden_citation_ids": ["restricted-form-v1@p1"]
  }]
}
```

## 2. Export the rankings independently

Run every case as its stated principal, recording the deployed revision and returning an empty `hits` array for a successful query with no results. Investigate transport or setup failures before exporting. Capture at least the first *k* positions, or all returned positions if fewer. A result with no citation gets `"citation_ids":[]`. Preserve repeated hits and citations when normalizing IDs. Hold `query_id`, exact query text, principal, tenant, knowledge base, submission and both timezone-aware timestamps constant. Equivalent timestamps with different offsets compare equal.

Produce one file from Fusion with `system` set to `fusion`, and independently produce the corresponding file from Nebula with `system` set to `nebula`. Use each system's actual revision.

```json
{
  "dataset_id": "holdout-1", "system": "fusion", "revision": "recorded-revision-id",
  "cases": [{
    "query_id": "q1",
    "query": "What was the August occurrence limit?",
    "scope": {
      "tenant_id": "tenant-a", "knowledge_base": "insurance", "submission_id": "s1", "principal_id": "reader-a",
      "valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-10T00:00:00Z"
    },
    "hits": [{"evidence_id": "limit-v1", "citation_ids": ["form-v1@p2"]}]
  }]
}
```

## 3. Score both exports

From the repository root with the project Python environment active, run the following command. Each UTF-8 JSON input is limited to 16 MiB. Both exports must cover exactly the independently labeled cases. An input mismatch terminates scoring with a nonzero exit code.

```bash
python scripts/score_retrieval.py --labels labels.json --fusion fusion.json --nebula nebula.json \
  --k 5 --output .local/retrieval-comparison.json
```

Read `systems.fusion.summary` and `systems.nebula.summary` together with their case counts. Pair individual results by `query_id` and `scope_sha256`. The report omits query text, evidence IDs and citation contents.

| Measure | Interpretation |
| --- | --- |
| `recall_at_k` | For each query, divide distinct relevant evidence retrieved in the original top *k* by all relevant labels. Average across queries with relevant labels. |
| `mrr_at_k` | Average the reciprocal rank of the first relevant hit across the same queries. A query with relevant labels and no top-*k* match contributes zero. |
| `citation_correctness_at_k` | Across all queries, divide the number of independently labeled correct (evidence ID, citation ID) pairs returned by the total pairs returned. Deduplicate identical pairs within each query. A citation attached to the wrong hit receives no credit. |
| `cited_recall_at_k` | Average the fraction of relevant evidence labels recovered with at least one correct citation. Read alongside citation correctness to see the effect of omitted citations. |
| `forbidden_hits_at_k` | Count ranked positions that exposed a labeled forbidden evidence ID or any labeled forbidden citation. A position matching both counts once. Inspect `queries_with_forbidden_hits` and `queries_with_forbidden_labels` to see the breach and coverage counts. |

Duplicates consume their original ranks. They cannot increase unique evidence recall or contribute the same citation pair twice. Repeated forbidden material still counts on each position where it appeared. Forbidden-only cases contribute to exposure and citation totals. Their recall and reciprocal rank are undefined. A metric with a zero denominator is JSON `null`.

A zero forbidden-hit count covers the labeled cases, supplied exports and chosen depth. Review rankings and labels behind discrepant scores before attributing a difference to either product. The scorer accepts authorized exports offline. It cannot establish label independence, verify a product's access enforcement or recover results an operator omitted.
