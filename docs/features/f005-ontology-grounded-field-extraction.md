# F005 — Ontology-grounded field extraction

Extract typed values with an ontology-defined field contract and a verbatim span in the parsed Markdown. The supplied profile models one policy and one coverage.

1. Read `GET /ontology/{kb}/bundle` to identify the active vocabulary, version and field profile. Submit the document through the [ingestion API](f004-content-understanding-ingestion.md).
2. Retrieve the candidate using `GET /knowledge/{kb}/submissions/{id}/reviews/{run_id}`. Compare its `ontology_sha256` with the active release. Use `fields_key` and `markdown_key` to inspect the archived observations and check the offsets against the exact Markdown. Check fact qualifiers such as currency and limit basis.
3. Inspect `errors` and each proposed value before approval. The operator can configure `FUSION_RECOVERY_PASSES` from 1 to 3 for bounded additional extraction attempts. When a required field is unresolved or a value fails validation, inspect the blocked candidate and correct its input before trying again. [Correction and approval](f006-canonical-bitemporal-facts.md)

**Validation.** Check missing fields, lexical types and misquoted spans using the recovery tests. Evaluate extraction accuracy with reviewed tenant documents across the document families actually used. [Recovery tests](../../tests/test_phase1_recovery_resolution.py) · [Application tests](../../tests/test_application.py) · [Evaluation workflow](../evals/API_EVALUATION.md)
