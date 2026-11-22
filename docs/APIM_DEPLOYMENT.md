# Publish the REST API through Azure API Management

The gateway exposes the operations from the checked-in OpenAPI contract at `https://<gateway>/ontology-fusion/v1`. It forwards requests to the authenticated FastAPI process in an existing Container App. An approved caller needs the same bearer token, application role and knowledge-base grant used by the backend. [API contract](../deploy/apim/openapi.json) · [Gateway policy](../deploy/apim/rest-policy.xml) · [MCP gateway and discovery](APIM_MCP.md)

## 1. Check the network and identity

Use an existing APIM service that can resolve and reach the application FQDN over HTTPS. For this deployment, the Container App accepts ingress from outside its Container Apps environment on a **private network**. The publisher checks that the environment uses an internal load balancer or has public network access disabled. With a private endpoint, configure private DNS, routing and endpoint approval. Restrict the app’s ingress IP rules to explicit **Allow** ranges for the APIM gateway subnet and any approved operations sources. The publisher checks each configured rule against the CIDRs supplied for this release. Verify that a client on another reachable subnet cannot call the backend directly. The publisher reads the existing ingress settings. It writes to the dedicated REST API and its named backend in APIM. [Container Apps networking](https://learn.microsoft.com/en-us/azure/container-apps/networking) · [Ingress IP restrictions](https://learn.microsoft.com/en-us/azure/container-apps/ip-restrictions) · [Backend setup](AZURE_DEPLOYMENT.md)

Use the same fixed Entra tenant UUID and API audience as the running app. Protected requests require a v2 token for that tenant and audience. The gateway passes the caller’s original Authorization header to FastAPI for role checks and on-behalf-of retrieval. Configure gateway and backend diagnostics to omit Authorization headers, request bodies and evidence content.

Use an operator identity with read access to the Container App and its environment, and management access for the dedicated APIM API, its operations, policy and named backend. Install Azure CLI with the Container Apps extension and sign in to Azure public cloud.

## 2. Publish the checked-in contract

Run `python scripts/export_openapi.py --check` from the accepted commit. Compare the candidate backend’s contract before publishing new operations to clients and record the contract digest with the image digest. [Design and compatibility gate](API_DESIGN.md) · [Candidate revision checks](AZURE_DEPLOYMENT.md#5-check-the-candidate-before-promoting-traffic)

From the repository root, set the environment variables below to existing resource identifiers. The Container App ID is a full ARM resource ID.

```bash
python deploy/apim/publish_rest.py \
  --subscription "$SUBSCRIPTION_ID" --resource-group "$APIM_RG" --service "$APIM_SERVICE" \
  --container-app-id "$CONTAINER_APP_ID" --tenant-id "$ENTRA_TENANT_ID" \
  --audience "$ENTRA_API_AUDIENCE" --allowed-origin-cidr "$APIM_SOURCE_CIDR"
```

Provide the gateway’s actual source range in `APIM_SOURCE_CIDR`. Repeat `--allowed-origin-cidr` for each authorized operations range.

The command manages API ID `ontology-fusion-rest-v1`. Reserve its path and serialize releases of this API. On first publication it creates an empty HTTPS API with an unreachable default backend. During every update, a temporary policy returns 503 while the publisher imports the contract, removes obsolete operations, and compares the resulting method/path pairs. After checking the operations, the publisher creates or updates `ontology-fusion-rest-v1-backend` with the application’s HTTPS origin. It checks the ownership marker before changing an existing backend and verifies certificate chain and hostname validation before reopening traffic. The final policy selects this backend by ID, which supports parent policies that already select a backend by ID. Reserve this backend for the REST API. [Set backend service policy](https://learn.microsoft.com/en-us/azure/api-management/set-backend-service-policy) An interrupted import or failed route comparison leaves the gate closed. Retrying the command reconciles the same API. Existing operation-specific policy overrides require review because they can change policy inheritance. Use a scheduled update window if clients cannot tolerate a brief 503. To roll back, run the publisher from the previously accepted commit with its matching backend revision. [Import behavior and OpenAPI limitations](https://learn.microsoft.com/en-us/azure/api-management/api-management-api-import-restrictions)

Azure API Management supports OpenAPI 3.1.0 for import, with limitations on schema features. FastAPI enforces the application’s Pydantic contracts. The publisher uses Azure CLI’s `OpenApiJson` format and the operation delete command’s `--if-match` option. [API import reference](https://learn.microsoft.com/en-us/cli/azure/apim/api#az-apim-api-import) · [Operation delete reference](https://learn.microsoft.com/en-us/cli/azure/apim/api/operation#az-apim-api-operation-delete)

The gateway permits anonymous GETs at the API root and `/healthz`. When Content-Length is available the gateway rejects oversized requests before forwarding. It rejects conflicting Content-Length and Transfer-Encoding with 400 and unsupported content encodings with 415. The upload ceiling is 25 MiB for document PUTs and 16 MiB for JSON POSTs. FastAPI counts received bytes before decoding, including streamed uploads with unknown lengths. [Entra token validation policy](https://learn.microsoft.com/en-us/azure/api-management/validate-azure-ad-token-policy)

## 3. Check public, authenticated and denied requests

Set `FUSION_REST_URL` to the gateway URL including `/ontology-fusion/v1`. A protected header file for an authorized reader can contain a single `Authorization: Bearer …` line. Keep it outside the checkout.

```bash
curl --fail-with-body "$FUSION_REST_URL/healthz"
curl --silent --output /dev/null --write-out '%{http_code}\n' "$FUSION_REST_URL/context"
curl --fail-with-body --header "@$READ_HEADER" "$FUSION_REST_URL/ontology/$KNOWLEDGE_BASE"
```

Expect Azure-mode health, 401 without a bearer token, and the approved ontology for an authorized reader. Repeat the ontology request with an ungranted knowledge base and expect 403. Check that the previous revision's deleted operations return 404. Inspect gateway and backend telemetry for one authorized request before moving traffic. The policy and publisher have local tests. Tenant acceptance also exercises real APIM import, Entra token validation, private connectivity and deployment propagation. [Backend acceptance](LIVE_ACCEPTANCE.md)
