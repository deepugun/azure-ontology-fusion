# Microsoft IQ November 2026 integration (implementation audit)

## Scope and source of truth

This change adds a read-only Foundry IQ knowledge-base retrieval adapter and a separate opt-in chatbot source. It does **not** claim that an Azure tenant has been configured, that Foundry IQ knowledge graphs have been provisioned, or that Retriever 1 was exercised. The authoritative bitemporal canonical-fact store and Git-reviewed ontology remain unchanged.

## Data flow

```mermaid
flowchart TD
  D[Submission and Content Understanding] --> O[Reviewed ontology TTL]
  F[Fabric ontology item] --> O
  O --> E[Ontology-grounded extraction]
  E --> C[Canonical bitemporal facts]
  C --> CHAT[Source-aware chatbot]
  KB[Existing Foundry IQ knowledge base] --> RET[Foundry IQ extractive retrieve]
  RET --> CHAT
  FM[Fabric ontology MCP, delegated user] --> CHAT
  WI[Work IQ, delegated user] --> CHAT
  WEB[Web IQ, explicitly public query] --> CHAT
  CHAT --> FB[Governed feedback review]
```

## Important decisions

1. **Retrieval, not graph creation:** Foundry IQ's new entity/topic graph configuration is preview and belongs to the already-provisioned knowledge source/knowledge base. This repo does not invent a graph-creation endpoint. Graph ontology bindings must be configured and verified using Microsoft-supported APIs/portal and then separately tested.
2. **REST retrieve contract:** `FoundryIQClient` calls `POST /knowledgebases/{name}/retrieve` with `2026-10-01` GA by default, `outputMode=extractiveData`, and `retrievalReasoningEffort.kind=minimal`. The `2026-11-01-preview` version is explicit opt-in. Microsoft Retriever 1 is a **knowledge-base model configuration**, not a client-side switch. Compare quality/cost using a separately configured preview KB.
3. **Fail closed on citations and partial results:** Retrieved chunks without retained references are rejected. HTTP 206 is not silently treated as complete evidence. No ambiguous POST retry. Source results are never committed as canonical truth.
4. **Permission propagation:** Service token is acquired for Search. For permission-aware knowledge sources, inject a separate user token provider to send `x-ms-query-source-authorization`. Without a user token, don't configure permission-restricted sources. The source ACL/RBAC settings must be validated in tenant.
5. **Fabric distinctions:** The GA Fabric IQ MCP server is for Power BI reports/semantic models. Fabric ontology MCP is item-specific and preview; it currently has a service-principal restriction. Keep their clients separate. The existing `FabricOntologyClient` dynamically discovers a steward-approved read-only tool contract.
6. **No hidden historical claims:** Live IQ results are current retrieval evidence, not valid-at/known-at canonical facts. The chatbot labels these sources separately.

## Configuration and integration

`FoundryIQClient(endpoint, knowledge_base, token_provider, preview=False, user_token_provider=None)` requires an existing `https://<name>.search.windows.net` endpoint and a knowledge base configured by your Azure team. Pass the client to `ChatService.answer(..., foundry_iq=client)` and set `ChatRequest.include_foundry_iq=True` explicitly. The existing source federation treats this client as synchronous and limits results to ten.

The live runtime binds each application knowledge base to a configured Search knowledge base through `FOUNDRY_IQ_KNOWLEDGE_BASES_JSON`. Set `FOUNDRY_IQ_ENDPOINT` and configure delegated token exchange. On each opted-in request it uses a Search-scoped service token and a separate delegated user token. Do not place tokens or document text in logs. The existing HTTP client caps responses at 2 MiB, disables redirects and does not retry POST.

## Live acceptance plan (not executed)

- Create or identify a knowledge base over the **same single synthetic submission**, with permission-aware ingestion configured appropriately.
- Verify the baseline GA extractive query, citations and source identity.
- Configure a separate preview KB with entity graph ontology bindings; test graph relationship questions and verify GQL/citation behavior in supported Foundry tooling.
- Configure Microsoft Retriever 1 on a preview KB, run identical queries against GA baseline and preview, compare grounded accuracy, citation coverage, latency, tokens and cost. Do not assume preview version alone enables Retriever 1.
- Connect the actual Fabric ontology item-specific MCP endpoint under delegated identity; verify tool discovery, schema, read-only policy and denied-access behavior.
- Run the same user question through the chatbot with Foundry IQ, Fabric ontology, Work IQ and Web IQ sources selected independently; verify explicit source labels and no unsupported historical claims.
- Verify negative cases: revoked document access, expired token, missing references, partial retrieval, schema drift, tenant feature unavailability.

## Microsoft references

- [Foundry IQ knowledge graphs and Retriever 1 announcement](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/foundry-iq-introducing-knowledge-graphs-engineered-for-agents/4572683)
- [Knowledge base retrieve](https://learn.microsoft.com/en-us/azure/search/agentic-retrieval-how-to-retrieve)
- [Retrieval reasoning effort and Retriever 1](https://learn.microsoft.com/en-us/azure/search/agentic-retrieval-how-to-set-retrieval-reasoning-effort)
- [Fabric ontology MCP](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-mcp-server)
- [Fabric IQ tool in Foundry](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/fabric-iq)
- [Fabric ontology as a Foundry IQ knowledge source](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-create-agent-foundry-iq)
- [Work IQ MCP](https://learn.microsoft.com/en-us/microsoft-365-copilot/extensibility/work-iq/mcp/overview)
