# F009 — Chatbot and source-aware retrieval

Ask a question about a submission as of a business date and a knowledge date. Each response identifies its ontology, sources and supporting evidence.

1. With `Knowledge.Read`, call `POST /chat` with `knowledge_base`, `submission_id`, `question`, `valid_at` and `known_at`. Start with canonical facts so the evidence can be compared directly with the scoped facts endpoint.
2. Inspect `answer_id`, `ontology_sha256`, `citations` and `sources`. Compare a cited source locator and value against the approved fact. Repeat with one changed date to verify the history.
3. Add one source at a time. Use `fabric_snapshot_keys` for an approved mapping's captured row, the relevant IQ flag for delegated retrieval, or `graph_query` for a bounded relationship traversal. For Web IQ supply a separately written `public_web_query`. External citations marked `external_live` reflect current retrieval. The source status explains empty results, missing configuration and denied access. [API examples](../API_WORKFLOW.md)

## Use the browser workbench

Open the REST gateway root ending in `/ontology-fusion/v1/` and select **Policy workbench**. Its direct link ends in `/#policy-workbench`. Enter the API bearer token, authorized knowledge base and submission. Set both UTC times in **Query context**. The knowledge assistant stays available in the header.

1. Ask about a policy field. Open an answer citation and select **Inspect entity history** to copy its subject and predicate. Read the timeline or enter an earlier pair of UTC times to compare the two snapshots. An empty timeline means the scoped API found no matching approved versions at those coordinates. With a configured graph projection, choose a published relationship and select **Browse related entities**. Open an outgoing edge to inspect its assertion, canonical version and source evidence, or continue from its target. A missing or stale projection is reported explicitly. [Graph operations](../graph/OPERATIONS.md)
2. For a USD each-occurrence check, enter a hypothetical minimum. Inspect the rule version, outcome, input versions and evidence. Before the first approval the assessment abstains.
3. To verify a quote, enter the original document extraction run ID from the ingestion receipt. Load its citations, compare the displayed candidate digest with the receipt, select a citation and verify it. The browser highlights the exact quote in its bounded Markdown excerpt and shows its locator and source digests. **Open this candidate in submission review** carries its run and digest into an available review entry stage.
4. Select **Load or refresh review stage** to see the state and history. A reader can check the history against the displayed revision and, when visible, its event digest. Callers with an allowed transition can enter the run ID and candidate digest from the receipt, choose a stage, give a reason and confirm the exact change. A reviewer working on an active candidate sees fixed run and digest fields. A version conflict requires a refresh and a new confirmation. Completing a review stage requires an existing exact-digest approval and commit receipt from the fact approval API. [Policy evidence workflow](../API_WORKFLOW.md#4-verify-evidence-and-compare-a-policy-over-time)

**Validation.** Use the evaluation workflow for a controlled evidence comparison. Tenant acceptance checks downstream consent, citations and current source availability for the actual caller. [Evaluation workflow](../evals/API_EVALUATION.md) · [Application tests](../../tests/test_application.py)

## Compare cited evidence from your answers

1. Keep the `answer_id` and the citation IDs referenced in each answer’s text. Select up to four of your own answers from one submission with the same release digest, business time and knowledge time.
2. With your current `Knowledge.Read` and submission access, send up to 16 proposed relationships to `POST /knowledge/{knowledge_base}/submissions/{submission_id}/conversation/hypotheses`. Each relationship can be `may_support`, `may_conflict` or `may_relate`.

   ```json
   {
     "hypotheses": [{
       "source": {"answer_id": "<first-answer-id>", "citation_id": "<cited-id>"},
       "relationship": "may_conflict",
       "target": {"answer_id": "<second-answer-id>", "citation_id": "<other-cited-id>"}
     }]
   }
   ```

3. Follow `verified_citation_links` to see which archived answer actually cited each reference. The `hypotheses` list contains your proposed relationships for this request. External references expose an opaque citation ID and source label. The graph exists only in the response. If an older answer lacks verified citation metadata, run the chat again at the required times and select its new answer and citation IDs. [API tests](../../tests/test_conversation_hypotheses.py)
