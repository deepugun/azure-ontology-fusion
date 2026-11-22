# Skilling 19: Foundry IQ, knowledge graphs, Retriever 1 and IQ federation

## Why this stack

Foundry IQ provides a managed retrieval layer over institutional documents; Fabric ontology describes structured business concepts. The authoritative bitemporal fact store stays separate so preview retrieval features cannot rewrite history.

## Architecture and code reading

1. Read `docs/MICROSOFT_IQ_2026_UPGRADE.md` and follow its diagram.
2. Read `src/ontology_fusion/integrations/foundry_iq.py` for the Search REST contract, token boundary, citation enforcement and preview switch.
3. Read `src/ontology_fusion/integrations/iq.py` for Fabric IQ versus ontology MCP distinctions.
4. Read `src/ontology_fusion/chat.py` and `contracts.py` for the explicit opt-in source flag and evidence federation.
5. Run `python -m pytest tests/test_foundry_iq.py -q` and change the mock to return an unknown reference or HTTP 206.

## Tradeoffs

- Foundry knowledge graphs: managed relationship retrieval, but public-preview limits and opaque internal graph history; do not replace canonical temporal facts.
- Retriever 1: lower-cost retrieval planning may improve quality, but must be configured on a preview knowledge base and benchmarked, not assumed.
- GA REST minimal extractive retrieval: deterministic and source-grounded; less flexible than model-planned retrieval.
- Fabric ontology MCP: semantic structured queries, but preview and user-delegation restrictions; do not confuse it with GA Power BI Fabric IQ MCP.

## Exercise

Using the same synthetic submission, create two separately configured knowledge bases: a GA baseline and a preview Retriever 1 variant. Compare the limit question, evidence citations, a cross-document endorsement question, denied access and p95 latency. Record actual results before claiming an improvement.
