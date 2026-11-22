# 12 — Work IQ: organizational evidence

## Mechanism

Work IQ contributes Microsoft 365 context under the signed-in user's permissions. The remote MCP endpoint is `https://workiq.svc.cloud.microsoft/mcp`. The `retrieve` tool is currently preview; it returns grounding material rather than the final chatbot answer. Discover its schema with `tools/list`.

Current retrieval results are in `structuredContent["application/vnd.ms-workiq.retrieval"].results`. The MCP `content` array may be empty even when results exist. Preserve each result's source metadata beside its Markdown. The `grounding` strategy uses Microsoft 365 indexed sources; `copilot` can include connected enterprise sources. Dataverse and Power BI are not currently supported retrieval sources on this path.

## Why this source; the alternative

A policy question may depend on an email clarification or an internal guideline absent from transactional data. Work IQ offers permission-aware access to that organizational context. Direct Graph queries can be preferable when the exact mailbox, message, or file is known and a narrow API operation suffices. Building a separate company-wide search index requires additional synchronization and access-control work.

This evidence does not automatically outrank an approved policy fact. The chatbot should explain a disagreement, identify sources and times, and offer a review path. It should not silently rewrite a limit because a recent email uses different wording.

## Identity and privacy boundary

The integration is delegated. A background application token cannot stand in for an arbitrary employee. Do not persist a user's retrieved content in a globally reusable cache. Permission changes and session scope must be respected on subsequent requests. Store feedback references and permitted audit metadata rather than copying unrestricted message bodies into the canonical graph.

## Read the code

Inspect `src/ontology_fusion/integrations/iq.py`, delegated token acquisition, and the chat evidence adapter. Find the authoritative structured-result parsing and the source-status response. A disabled or unauthorized provider should be visible as unavailable, not return a fabricated success.

## Fifteen-minute exercise

Run the Work IQ contract test for the same submission context. Confirm that nonempty structured results are accepted when `content` is empty. Simulate permission denial. Explain how the chatbot can still answer from approved local facts while stating that Work IQ was unavailable.

## Primary references

- [Work IQ overview](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq)
- [Retrieve tool](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/mcp/retrieve)
- [Permissions](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/permissions)
- [MCP tool reference](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/mcp/tool-reference)
