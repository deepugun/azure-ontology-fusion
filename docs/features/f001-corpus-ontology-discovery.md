# F001 — Corpus ontology discovery

Propose classes and properties from the language used in Markdown documents. Use a separate source ID for each document so a reviewer can trace a proposal to its evidence.

1. A steward sends `POST /ontology/{kb}/discover` with `sources` containing `source_id` and `markdown` for each document. Optionally choose a namespace and a minimum number of distinct sources. The deployed runtime needs a configured discovery model.
2. Inspect `coverage`, `conflicts` and `extensions`. Compare quoted evidence and offsets with the submitted text. Resolve competing definitions and check the full IRI before accepting a proposed term.
3. Pass the reviewed report as `discovery` to `POST /ontology/{kb}/generate`. Record the resulting `draft_sha256`. The steward can now validate and review the draft against the serving vocabulary. [API requests and response examples](../API_WORKFLOW.md)

**Validation.** Discovery tests cover evidence grounding and source-count thresholds. HTTP tests exercise model availability and authorization. Live acceptance evaluates vocabulary quality on a reviewed tenant corpus. [Discovery tests](../../tests/test_discovery.py) · [HTTP tests](../../tests/test_ontology_authoring_api.py) · [Evaluation workflow](../evals/API_EVALUATION.md)
