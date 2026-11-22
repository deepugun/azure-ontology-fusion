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

Connect a local MCP client according to the README. List the available tools, read ontology context, and ask a fact question for the single sample. Submit feedback and confirm it creates a review item rather than mutating the fact. Then inspect a mock downstream response containing an unfamiliar tool or schema and confirm it cannot become an arbitrary write path.

## Primary references

- [Official Python SDK](https://github.com/modelcontextprotocol/python-sdk)
- [MCP specification](https://modelcontextprotocol.io/specification/latest)
- [MCP security guidance](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices)
- [Fabric IQ MCP client requirements](https://learn.microsoft.com/en-us/fabric/iq/connectors/fabric-iq-mcp)
