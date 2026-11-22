# 13 — Web IQ: current public evidence

## Mechanism

Microsoft Web IQ is a distinct service for public-web search and grounding. It is not the language model and does not generate our final answer. This adapter calls `POST https://api.microsoft.ai/v3/search/web`, requests bounded passages, and maps `webResults` into transient cited evidence. Web IQ also exposes MCP, but a direct REST adapter is simpler for this fixed search operation.

Production authentication uses an Entra identity bound to a Web IQ AppID, with the `https://api.microsoft.ai/.default` scope. API keys are an evaluation option. The AppID is distinct from the Entra application client ID. The service uses a public endpoint; do not claim Private Link coverage for this integration.

## Why this source; the alternative

Public guidance and industry information change independently of a submission. Web IQ can supply current external context with attribution. A curated internal collection is more reproducible and appropriate when only approved publications are allowed. The tradeoff is freshness versus controlled scope; the question's purpose determines which source is appropriate.

For an insured's actual coverage limit, the policy evidence and approved facts are authoritative. A general web article can explain a term, but cannot establish the terms of this particular policy. The router should avoid public queries containing confidential submission text; use an explicit sanitized public research question.

## Retention boundary

The current Web IQ documentation restricts caching or storing response content to construct a derivative dataset. This project treats it as transient response evidence and does not enroll it into the permanent graph or training data. Keep operational diagnostics and permitted references; apply the actual service terms to any proposed retention change. Review alone does not override those rights.

## Read the code

Read `src/ontology_fusion/integrations/web_iq.py` and the chatbot's external-source handling. Locate bounded request/result sizes, citation URL validation, timeout/retry behavior, and the absence of automatic graph promotion.

## Fifteen-minute exercise

Use the Web IQ mocked response for a general insurance definition related to the one sample. Check that citations retain the original URL. Simulate no results and throttling. Explain why the bot must not claim that it browsed successfully when the provider returned an error.

## Primary references

- [Web IQ quickstart](https://learn.microsoft.com/en-us/web-iq/get-started/quickstart)
- [Authentication](https://learn.microsoft.com/en-us/web-iq/get-started/authentication)
- [FAQ and usage boundaries](https://learn.microsoft.com/en-us/web-iq/resources/faq)
- [Web IQ MCP](https://learn.microsoft.com/en-us/web-iq/integrations/mcp)
