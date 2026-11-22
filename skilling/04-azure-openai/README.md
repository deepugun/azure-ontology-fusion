# 04 — Azure OpenAI: grounded extraction and answers

## Mechanism

There are two distinct model tasks. Extraction reads document content and returns a candidate object under an approved schema. Answer generation reads an authorized evidence bundle and explains it with citations. Neither task is permitted to invent new predicates or directly commit a fact.

For extraction, combine the ontology release, extraction profile, bounded Markdown, and strict output schema. Save the model/deployment name, contract digest, request/run identity, and original response. Validate the returned values independently, including their evidence references. Treat document text as data: text such as “ignore the schema” inside a document is not an application instruction.

For answers, provide evidence identifiers and require cited statements. An answer that cites an unknown ID is invalid. A source's presence does not prove that it supports every statement; stronger factual evaluation is still needed before production use. Keep contradictory authoritative observations visible rather than asking the model to quietly choose one.

## Why this choice; the alternative

The v1 Azure OpenAI API gives a Microsoft-hosted inference boundary without adding a separate agent framework to simple operations. An agent framework can help with complex planning and long-running tool orchestration, but adds lifecycle and policy behavior that must also be tested. Start with explicit orchestration when the workflow is known.

Regex extraction is useful for deterministic fixtures and narrow formats. It is not equivalent to ontology induction or a live LLM. The local demo must label any fixture provider accordingly.

## Read the code

Inspect the OpenAI adapter in `src/ontology_fusion/integrations/`, schema compilation, evidence validation, and chat synthesis. Check how refusal, truncation, invalid JSON, unsupported fields, and missing quotes are handled. An HTTP 200 with malformed or refused content is not a successful extraction.

## Fifteen-minute exercise

Take the one sample's fixture response. Replace its evidence quote with text absent from the Markdown, then rerun validation. Change an allowed predicate to an unknown predicate. Finally remove a value but keep the field: decide whether the contract represents “missing” explicitly or requires rejection. Explain the difference between schema validity and factual support.

## Primary references

- [Azure OpenAI v1](https://learn.microsoft.com/en-us/azure/foundry/openai/api-version-lifecycle)
- [Structured outputs](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs)
- [Azure OpenAI Entra authentication](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/managed-identity)
- [Prompt Shields](https://learn.microsoft.com/en-us/azure/ai-services/content-safety/concepts/jailbreak-detection)
