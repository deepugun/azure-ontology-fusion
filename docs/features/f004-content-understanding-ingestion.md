# F004 — Content Understanding ingestion

Parse a source document with the configured Azure Content Understanding analyzer and preserve the original bytes, analyzer response and Markdown in the submission's archive.

1. Use an identity with `Knowledge.Ingest` and a grant for the target knowledge base. Send the PDF bytes with `Content-Type: application/pdf` to `PUT /knowledge/{kb}/submissions/{id}/documents/{document_id}`. The upload limit is 25 MiB.
2. On HTTP 202, record `run_id`, `source_sha256`, `markdown_sha256` and `markdown_key`. Ingestion has already attempted extraction. Inspect `status` and `errors` to see whether the candidate is ready for review.
3. A reader retrieves the staged record from `GET /knowledge/{kb}/submissions/{id}/reviews/{run_id}`. Repeating the same staged input with the same processing configuration reuses its candidate. Correct the source or configuration when a candidate is blocked. [Ingestion and review](../API_WORKFLOW.md)

**Validation.** Check the archived source digest against the original file. Adapter tests exercise polling and malformed responses. Only a tenant run with a configured analyzer establishes actual PDF parsing, storage writes and service identity access. [Adapter tests](../../tests/test_integrations.py) · [Live acceptance](../LIVE_ACCEPTANCE.md)
