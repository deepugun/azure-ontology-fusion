# 11 — Model Context Protocol

## Mechanism

MCP standardizes how an AI client discovers and invokes tools and reads resources. Our application exposes ontology context, governed retrieval, and feedback operations. It also acts as a client to supported Microsoft IQ services. Those are separate directions: implementing an MCP server does not automatically connect all downstream services.

A client initializes the protocol, lists tools, validates the advertised input schema, and calls an allowed tool. Streamable HTTP is the remote transport. The project pins the tested MCP Python SDK contract; do not copy examples for a different major version. In the pinned 1.x client, `ClientSession` and `streamable_http_client` are the relevant abstractions. The upstream main branch may show v2 `MCPServer` and `Client` examples.

Tools are not unrestricted RPC. Expose narrow operations, attach the authenticated principal, enforce scope in the underlying service, and return structured results. A tool should not accept arbitrary SQL, a caller-chosen tenant privilege, or a URL that receives credentials without validation.

## Why MCP; the alternative

MCP lets multiple clients use the same governed application functions. A REST API remains useful for web UI and conventional integration. The business service must be shared between them; duplicating approval logic in a tool handler and HTTP route creates policy drift. An MCP-only design can complicate non-agent integrations, so this repository keeps the core independent of either transport.

## Read the code

Inspect the MCP server, API/service boundary, and `src/ontology_fusion/integrations/iq.py`. Locate per-call identity, tool allowlists, schema discovery, error handling, and connection cleanup. Never treat tool annotations as authorization enforcement.

## Fifteen-minute exercise

1. From the repository root with the project environment active, run `ontology-fusion demo --output .local/mcp-lab`. This creates the synthetic submission and its approved facts.
2. In your MCP client, configure a local stdio server with command `ontology-fusion-mcp`, arguments `--project . --data .local/mcp-lab`, the repository root as its working directory, and `FUSION_MCP_ACCESS=read-only` in its environment. Restart the server. The client’s `tools/list` response should contain `get_ontology`, `query_facts`, `search_approved_evidence` and `assess_published_gl_guideline`. A live PostgreSQL deployment also registers `graph_snapshot` and `graph_neighbors`.
3. Call `get_ontology` with `{"knowledge_base":"insurance"}`. Compare the release digest with the result from `query_facts` using the input below. Find `EachOccurrenceLimit` and confirm that the August limit as known on November 10 is `2000000`.

   ```json
   {"knowledge_base":"insurance","submission_id":"submission-001","valid_at":"2026-08-01T00:00:00Z","known_at":"2026-11-10T00:00:00Z"}
   ```

4. Run `python -m pytest -q tests/test_mcp.py`. The protocol tests call the omitted chat and feedback tools directly, confirm the server rejects them, and check read access against a signed caller token and the active release. Chat can contact external sources and archives an answer. Feedback writes a review item.
5. For a local feedback exercise, restart the same server with `FUSION_MCP_ACCESS=read-write`, the compatibility default. List tools again. Use `ask_knowledge` to obtain an answer ID and `submit_feedback` to create a review item for that answer. Repeat the fact query to verify that the approved limit still reads `2000000`.

The read-only profile is recommended when deploying an MCP endpoint for agents. The gateway runbook includes an exact tool-inventory check. [Deploy and verify MCP](../../docs/APIM_MCP.md)

## Primary references

- [Official Python SDK](https://github.com/modelcontextprotocol/python-sdk)
- [MCP specification](https://modelcontextprotocol.io/specification/latest)
- [MCP security guidance](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices)
- [Fabric IQ MCP client requirements](https://learn.microsoft.com/en-us/fabric/iq/connectors/fabric-iq-mcp)
