# 03 — Azure Content Understanding

## Mechanism

An analyzer is a reusable service configuration defining how content is parsed and what is returned. The application submits a document, tracks the long-running operation, and stores both the complete result and Markdown. Layout-derived Markdown gives the next stage text with headings, tables, and ordering that is easier to interpret than disconnected OCR words.

The GA contract uses API version `2025-11-01`. New preview capabilities use a separate version and must be opted into intentionally. The existing resource endpoint is not a Foundry project URL. Analyzer setup is included as application configuration; resource/network/model provisioning remains outside this repository.

The client must bound upload size, request duration, polling attempts, and response size. Poll URLs are security-sensitive: validate that an operation location remains on the configured trusted service before attaching credentials. A delayed operation is not success. Persist its ID so an operator can distinguish failure from work still in progress.

## Why this service; the alternative

Content Understanding provides a Microsoft-hosted path from mixed content to reusable text and structured results. Azure Document Intelligence is also a strong choice for document layout and established document models. Native Content Understanding fields can remove a separate extraction call for fixed document families. Here the additional LLM stage makes ontology grounding explicit and allows the same preserved Markdown to support discovery, extraction, and retrieval.

This is a deliberate cost/latency tradeoff. Test the cheaper native-fields path if the schema is stable; retain the same evidence and approval requirements.

## Read the code

Inspect the Content Understanding adapter under `src/ontology_fusion/integrations/`, analyzer configuration, and the analyzer setup CLI command. Check create/analyze/poll contract tests. Then locate the pipeline step that preserves result JSON and exact Markdown before model extraction.

## Fifteen-minute exercise

Use the local analyzer fixture for the one submission and inspect its Markdown. Locate the each-occurrence limit and distinguish it from the general aggregate. In the adapter tests, simulate a delayed operation, a terminal error, and an operation URL on a different host. Explain why the latter must fail before sending credentials.

For a live run, use only the root README's explicit cloud command against your configured resource. The offline fixture does not demonstrate OCR accuracy.

## Primary references

- [Content Understanding overview](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/overview)
- [Analyzer reference](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/concepts/analyzer-reference)
- [Prebuilt analyzers](https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/concepts/prebuilt-analyzers)
- [Analyze REST contract](https://learn.microsoft.com/en-us/rest/api/contentunderstanding/content-analyzers/analyze?view=rest-contentunderstanding-2025-11-01)
