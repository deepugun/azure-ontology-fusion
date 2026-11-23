# Publish the MCP transport through Azure API Management

The public MCP resource is `https://<gateway>/ontology-fusion/mcp`. The gateway forwards MCP requests to the live MCP Container App at `/mcp`. The separate REST API uses the HTTP application container. MCP clients use a v2 Entra access token issued for the application’s API audience.

| Public operation | Backend operation | Identity |
| --- | --- | --- |
| `POST /ontology-fusion/mcp` | `POST /mcp` for initialization, notifications and tools | Original caller bearer, verified by APIM and the MCP server |
| `GET /ontology-fusion/mcp` | `GET /mcp` for a client that requests an event stream | Same bearer |
| `DELETE /ontology-fusion/mcp` | `DELETE /mcp` for a client requesting session termination | Same bearer. The current stateless server responds 405 |
| `GET /.well-known/oauth-protected-resource/ontology-fusion/mcp` | Same SDK-generated metadata path | Anonymous discovery |

## 1. Configure the MCP backend

Use a dedicated MCP Container App with the release image, approved ontology, runtime role and environment configuration from the [deployment guide](AZURE_DEPLOYMENT.md). Set its command to `ontology-fusion-mcp` with these arguments.

```text
--project /app --data /tmp/fusion --live --transport streamable-http --host 0.0.0.0 --port 8001
```

Use ingress target port 8001 with TLS between APIM and the Container App ingress. Set `FUSION_MCP_RESOURCE_URL=https://<gateway>/ontology-fusion/mcp` using the public hostname clients will use and the exact path shown. Set `ENTRA_TENANT_ID`, `ENTRA_API_AUDIENCE` and `KNOWLEDGE_ACCESS_JSON` for the same approved release. The MCP process serves its own routes. Use a TCP process probe on 8001 or its anonymous resource-metadata route for HTTP probes. The REST application's `/healthz` belongs to the API process.

Set `FUSION_MCP_ACCESS=read-only` on the MCP Container App revision that serves agents. The server selects its tools at startup. Each tool requires the caller’s `Knowledge.Read` role and active-release knowledge-base grant. Submission reads bind the submission to the tenant from the verified token. Mount the same reviewed document grants file as the REST service when using source-specific visibility. [Document visibility](DOCUMENT_VISIBILITY.md)

| MCP profile | Tools registered |
| --- | --- |
| `read-only` (recommended for agents) | `get_ontology`, `query_facts`, `search_approved_evidence`, `assess_published_gl_guideline`, plus `graph_snapshot` and `graph_neighbors` when live PostgreSQL is configured |
| `read-write` (default when unset) | The same reads, plus `ask_knowledge` and `submit_feedback` |

For a scoped search, call `search_approved_evidence` with `knowledge_base`, `submission_id` and a `request` object. Supply `query`, `valid_at` and `known_at`. Set `limit` to 1–10 and optionally set `root_subject` to a full entity IRI. The result includes matched terms, approved fact versions and any approved edge connecting the hit to the root.

For a published general-liability minimum, call `assess_published_gl_guideline` with the same knowledge base and submission, a steward-approved `guideline_sha256`, and a `times` object with `valid_at` and `known_at`. Obtain the digest from the reviewed guideline release. The tool checks the release scope, integrity, approval time and business interval before returning an assessment. Inspect the outcome, reason, basis digest and supporting versions. Both tools use the REST implementation and complete submission visibility. They read canonical evidence without invoking a model or recording a decision.

Chat archives an answer receipt and can call external IQ services. Feedback creates a review item. The read-only server rejects direct calls to both tool names. A stale graph returns a tool error and requires a separately authorized rebuild. This setting controls the MCP endpoint. REST access and database privileges are configured separately.

Place the backend behind a network boundary reachable by APIM. For example, use an internal Container Apps environment with private DNS and routing from the APIM gateway, or an environment private endpoint with public network access disabled. Confirm that the app's ingress accepts calls from the APIM network and that a client on the public Internet cannot reach the direct backend. In Container Apps, environment-only *app* ingress can limit access to other apps in that environment. Match the ingress setting to the selected network topology. Restrict ingress to the APIM gateway subnet and approved operations sources. Verify that another client on a reachable private subnet cannot contact the backend directly. [Container Apps networking](https://learn.microsoft.com/en-us/azure/container-apps/networking)

## 2. Apply the MCP gateway configuration

Set `RG` to the APIM resource group, `APIM` to the existing gateway instance, `MCP_APP_RG` and `MCP_APP` to the MCP backend, and `TENANT` and `AUDIENCE` to the exact backend token settings. Set `GATEWAY_HOST` to the existing HTTPS gateway hostname, including a configured custom domain if applicable. Run from the repository root in Bash with Azure CLI and Bicep available.

```bash
template=deploy/apim/mcp.bicep
params=("apimName=$APIM" "mcpAppName=$MCP_APP" "mcpAppResourceGroup=$MCP_APP_RG"
        "tenantId=$TENANT" "apiAudience=$AUDIENCE" "publicGatewayHost=$GATEWAY_HOST")
az deployment group what-if -g "$RG" --template-file "$template" --parameters "${params[@]}"
az deployment group create -g "$RG" -n ontology-fusion-mcp --mode Incremental \
  --template-file "$template" --parameters "${params[@]}" --query properties.outputs
```

The template owns the `ontology-fusion-mcp` and `ontology-fusion-mcp-discovery` APIs, the `ontology-fusion-mcp-backend` backend, and three `fusion-mcp-*` named values. Both routes explicitly select this HTTPS backend with certificate name and chain validation. The template obtains its FQDN from the selected Container App. Record the current gateway configuration before updating an existing installation. Verify that inherited policies permit anonymous metadata, preserve the user identity, and allow unbuffered GET streams. Keep bearer headers and request and response bodies out of gateway tracing and payload logging. [MCP template](../deploy/apim/mcp.bicep) · [APIM JWT validation](https://learn.microsoft.com/en-us/azure/api-management/validate-jwt-policy) · [APIM event streams](https://learn.microsoft.com/en-us/azure/api-management/how-to-server-sent-events)

The transport policy validates signature, expiration, tenant issuer and audience. A missing or rejected bearer produces a 401 challenge carrying the public `resource_metadata` URL. The server validates the caller again and enforces per-tool roles, tenant, approved release and knowledge-base grants. APIM passes `Accept`, `Content-Type`, `MCP-Protocol-Version`, `Mcp-Session-Id`, `Last-Event-ID` and `Origin` through to the backend. Responses preserve the backend's HTTP status and transport headers. The gateway uses one unbuffered forward operation per request. [Transport policy](../deploy/apim/mcp-transport-policy.xml) · [Discovery policy](../deploy/apim/mcp-discovery-policy.xml)

## 3. Verify the public contract

For a change shared with REST, run the OpenAPI compatibility gate and the relevant tool tests (`python -m pytest -q tests/test_mcp.py tests/test_apim_mcp.py`). REST operations are published from OpenAPI. MCP clients discover the tool names and input schemas at runtime. Compare the affected tool in `tools/list` and invoke it with the same caller scope after deployment. [API design and release checks](API_DESIGN.md)

Run from the client network. These checks use `curl` and `jq`.

```bash
set -euo pipefail
MCP_URL="https://$GATEWAY_HOST/ontology-fusion/mcp"
METADATA_URL="https://$GATEWAY_HOST/.well-known/oauth-protected-resource/ontology-fusion/mcp"
RESPONSE_HEADERS=$(mktemp)
status=$(curl -sS -D "$RESPONSE_HEADERS" -o /dev/null -w '%{http_code}' -X POST "$MCP_URL")
test "$status" = 401
grep -Fi "resource_metadata=\"$METADATA_URL\"" "$RESPONSE_HEADERS"
curl --fail --silent --show-error "$METADATA_URL" | jq -e \
  --arg url "$MCP_URL" --arg issuer "https://login.microsoftonline.com/$TENANT/v2.0" \
  '.resource == $url and (.authorization_servers | index($issuer) != null)'
```

Set `READ_HEADER` to an access-controlled temporary file containing the full `Authorization: Bearer …` header for a user with `Knowledge.Read` and a grant on the loaded release. Point an OAuth-capable MCP client at `MCP_URL` for the full authorization-code flow. For a transport test with the existing token, initialize, acknowledge initialization, then list tools.

```bash
headers=(-H "@$READ_HEADER" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream')
version=$(curl --fail -sS "${headers[@]}" "$MCP_URL" --data-binary \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"release-check","version":"1"}}}' \
  | jq -er '.result.protocolVersion')
headers+=(-H "MCP-Protocol-Version: $version")
test "$(curl -sS -o /dev/null -w '%{http_code}' "${headers[@]}" "$MCP_URL" \
  --data-binary '{"jsonrpc":"2.0","method":"notifications/initialized"}')" = 202
curl --fail -sS "${headers[@]}" "$MCP_URL" --data-binary \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' \
  | jq -e '[.result.tools[].name] | sort == ["assess_published_gl_guideline","get_ontology","graph_neighbors","graph_snapshot","query_facts","search_approved_evidence"]'
```

The expected list above is for a live read-only PostgreSQL deployment. Verify a direct call to an excluded tool fails during dispatch.

```bash
curl --fail -sS "${headers[@]}" "$MCP_URL" --data-binary \
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"ask_knowledge","arguments":{}}}' \
  | jq -e '.result.isError and any(.result.content[]; (.text // "") | contains("Unknown tool"))'
```

The supplied server uses stateless Streamable HTTP with JSON responses. For a server that issues `Mcp-Session-Id` at initialization, send that same value on subsequent transport requests. Check a scoped `get_ontology` call and a denied KB with the release's test principals. Repeat the unauthenticated test with an expired token or one for another audience. Record the gateway hostname, API IDs, backend revision, metadata URL and test outcomes before directing clients to the endpoint.
