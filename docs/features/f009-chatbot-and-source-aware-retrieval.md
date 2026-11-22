# F009 — Chatbot and source-aware retrieval

Ask a question about a submission as of a business date and a knowledge date. Each response identifies its ontology, sources and supporting evidence.

1. With `Knowledge.Read`, call `POST /chat` with `knowledge_base`, `submission_id`, `question`, `valid_at` and `known_at`. Start with canonical facts so the evidence can be compared directly with the scoped facts endpoint.
2. Inspect `answer_id`, `ontology_sha256`, `citations` and `sources`. Compare a cited source locator and value against the approved fact. Repeat with one changed date to verify the history.
3. Add one source at a time. Use `fabric_snapshot_keys` for an approved mapping's captured row, the relevant IQ flag for delegated retrieval, or `graph_query` for a bounded relationship traversal. For Web IQ supply a separately written `public_web_query`. External citations marked `external_live` reflect current retrieval. The source status explains empty results, missing configuration and denied access. [API examples](../API_WORKFLOW.md)

**Validation.** Use the evaluation workflow for a controlled evidence comparison. Tenant acceptance checks downstream consent, citations and current source availability for the actual caller. [Evaluation workflow](../evals/API_EVALUATION.md) · [Application tests](../../tests/test_application.py)
