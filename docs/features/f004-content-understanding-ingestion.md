# F004 — Content Understanding ingestion

The submission archive preserves the original bytes, parse metadata and extraction Markdown. The upload media type selects how the application obtains the Markdown.

1. Use an identity with `Knowledge.Ingest` and a grant for the target knowledge base. Send the source bytes to `PUT /knowledge/{kb}/submissions/{id}/documents/{document_id}`. The upload limit is 25 MiB. Select a media type from the table below.
2. On HTTP 202, record `run_id`, `source_sha256`, `markdown_sha256` and `markdown_key`. Ingestion has already attempted extraction. Inspect `status` and `errors` to see whether the candidate is ready for review.
3. A reader retrieves the staged record from `GET /knowledge/{kb}/submissions/{id}/reviews/{run_id}`. Repeating the same staged input with the same processing configuration reuses its candidate. Correct the source or configuration when a candidate is blocked. [Ingestion and review](../API_WORKFLOW.md)

| Upload media type | Live ingestion behavior |
| --- | --- |
| `text/markdown` | Decode strict UTF-8 directly. Preserve Unicode code points, line endings and the byte-order mark if present. Character offsets refer to this exact text. The archived parse metadata records `mode=native_text`. |
| `application/pdf` | Send the unchanged bytes to the configured Azure analyzer and archive its response. |
| `application/octet-stream` | Recognize a PDF, PNG, JPEG or classic TIFF header, then send the original bytes with the identified media type. An unrecognized header fails ingestion. Use `text/markdown` for a Markdown file. |

**Validation.** Check the archived source digest against the original file. For native Markdown, the source and Markdown SHA-256 digests match. Adapter tests cover Unicode evidence offsets, binary dispatch, polling and malformed input. A tenant run verifies the deployed analyzer, storage writes and service identity access. [Adapter tests](../../tests/test_integrations.py) · [Live acceptance](../LIVE_ACCEPTANCE.md)
