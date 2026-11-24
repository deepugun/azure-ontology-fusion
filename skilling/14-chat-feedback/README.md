# 14 — Chat, source visibility, and feedback

## Mechanism

The chat service combines authorized evidence from several lanes: approved document facts, mapped Fabric data, Work IQ context, and permitted Web IQ research. The ontology supplies meanings, accepted predicates, relationships, and mapping context. It does not make every retrieved paragraph a canonical triple.

A useful response includes the answer, citation identifiers/links, source statuses, ontology release, and valid/knowledge times. The browser UI renders those fields explicitly. A user should be able to distinguish a local demonstration, a configured live source, a queried source, and an unavailable source.

The local demo may use deterministic answer assembly so the application can be tested without a model. The Azure mode can use a configured language-model deployment over the same evidence structure. Label the distinction; a deterministic evidence summary is not a live LLM evaluation.

## Why explicit orchestration; the alternative

An unconstrained agent can choose useful tools dynamically, but also increases uncertainty about cost, data movement, and writes. This implementation starts with narrow read operations and explicit feedback. More autonomous routing can be added after evaluating tool choice, citation quality, scope enforcement, and failure handling.

The UI is intentionally a small application surface, not a separate complex frontend platform. Standard browser HTML/JavaScript is enough to inspect source badges, time controls, ontology context, and feedback. A richer React application can be appropriate for a multi-role stewardship workbench later.

## Feedback loop

Feedback is attached to an answer and its evidence. A reviewer decides whether the problem is a wrong field, wrong identity, missing source, misleading answer, or missing ontology concept. Fact correction and ontology release are separate actions. The bot cannot grant itself approval by recording its own suggestion.

Accepted feedback should create a regression assertion using the same sample scenario. Record what behavior changed and why. A better answer is not necessarily a new model: fixing a source binding or retrieval scope may solve the error more reliably.

## Read the code and exercise

Use the [combined IQ retrieval check](../../docs/LIVE_ACCEPTANCE.md#7-verify-the-chatbots-source-lanes) to compare the same request for two readers with different upstream access. Inspect the source statuses and citation IDs. Read the chat/retrieval service, feedback persistence, API routes, MCP tools, and UI assets. Ask one question about the sample's limit. Submit a correction suggestion. Confirm the original fact remains unchanged until an authorized review/commit path runs. Ask a historical question before and after the correction.

## References

- [Project architecture](../../docs/ARCHITECTURE.md)
- [Grounded model output](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs)
- [Ontology agent integration choices](https://learn.microsoft.com/en-us/fabric/iq/ontology/concepts-agent-integration)
- [MCP security](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices)
