# Azure Ontology Fusion | Sandbox infrastructure handoff

[Download the Word handoff](Azure%20Ontology%20Fusion%20-%20Sandbox%20Infrastructure%20Handoff.docx) · [Cover email](email-to-infra.txt)

**For the infrastructure and identity teams · 23 November 2026 · Azure public cloud**

**Decision requested.** Reserve the network ranges, confirm a region with HorizonDB and the required AI quota, and agree which outbound services the sandbox may use. The application owner will create the Azure resources manually. Infrastructure will make them reachable, establish private DNS and approve network access. The identity team will approve role assignments and any delegated consent. The owner and infrastructure will run the acceptance checks together.

## 1. Architecture and ownership

**First purchase decision.** Reuse a private registry if available. With a new Basic registry, one Developer gateway and the smallest HorizonDB writer, the example fixed subtotal is **about USD 320/month** before usage and networking. See section 3.

Start with one sandbox resource group, one approved knowledge base (KB), synthetic documents and one region where feasible. The proposed gateway is reachable by corporate users and agent clients on the approved network. An off-network agent needs an approved path into the corporate network or a separately reviewed ingress design. Use existing shared network and monitoring services where permitted.

| Traffic path | What it accomplishes |
|---|---|
| Corporate client gets an Entra token, then calls API Management (APIM) → private Container Apps | Entra issues the API token. APIM forwards it to either the REST app and its browser UI, or the separate Model Context Protocol (MCP) agent app. Both apps enforce roles and knowledge-base grants. |
| REST app → Content Understanding → REST app → Azure OpenAI | A PDF is converted into Markdown. The application submits grounded text and the approved extraction schema to the model. Native Markdown can skip conversion. A steward reviews ontology changes. |
| App → Blob Storage and HorizonDB | Blob holds sources, evidence, proposals and review receipts. HorizonDB holds approved time-versioned facts, graph projections and the outbox. The serving ontology is an approved Turtle/profile bundle in the application image. |
| Reader or agent → APIM → app → scoped evidence | Readers can verify citations, search evidence, query the graph and replay a decision. Optional IQ sources run only when configured and requested. |
| App telemetry → Application Insights → Log Analytics | Operational telemetry is distinct from the business audit in Blob and HorizonDB. Configure resource diagnostics separately for the gateway, database and other selected services. |

**Build order and handoff**

1. **Infrastructure** reserves network ranges and returns the region, network IDs and approved client and operations sources.
2. **Application owner** creates resources and identities, then shares IDs, hostnames and Private Link requests.
3. **Infrastructure** approves connections, links DNS, applies routes and firewall rules, then tests from the relevant networks.
4. **Application owner** deploys the database schema, analyzer, model, application image and gateway routes.
5. **Both teams** sign off on the access, sample document and audit checks in section 7.

## 2. Provision manually — gateway, hosting and identity

| Resource and purpose | Lowest-cost suitable sandbox start |
|---|---|
| Azure API Management — sole client gateway | Reuse a suitable gateway or create **classic Developer, one unit**, in **internal VNet mode**. It supports private origins and is intended for nonproduction, with no production SLA. The repo publishes REST and an HTTP proxy for streamable MCP plus discovery. A separate native MCP gateway registration is unnecessary. |
| Azure Container Apps (ACA) — API/UI and MCP processes | **One workload-profiles environment**, internal load balancer, built-in **Consumption** profile. Create **two apps** from the same release image. Start each at **0.5 vCPU / 1 GiB**, min 0, max 1 for single-user testing. The platform floor is 0.25 vCPU / 0.5 GiB. Verify peak memory on PDF ingestion and cold starts. Temporarily set min 1 for latency-sensitive testing. |
| Azure Container Registry — built images | Reuse the corporate registry. For a new registry with approved public egress, **Basic**, authenticated pulls, admin account disabled, ARM-audience tokens enabled for identity-based pulls. Basic uses its public service endpoint. Private Link and dedicated data endpoints require **Premium**. Prefer a shared private registry where available. |
| Microsoft Entra ID and managed identities — auth | Use the existing tenant, a single-tenant API app registration exposing the API roles, and an approved OAuth client for test users/agents. Use separate user-assigned managed identities (MIs) for independently privileged workloads. The deployer needs permission to attach the identity (e.g. Managed Identity Operator) and update ACA. The role administrator needs roleAssignments/write at the target scope. Basic app roles and token issuance use the existing tenant. |
| Key Vault — secret references | Reuse an existing vault or create **Standard** when enabling delegated IQ (OBO client secret) or another actual secret. The core HorizonDB connection uses an Entra token and a passwordless DSN. ACA can use a versioned vault secret reference. |
| VNet, DNS, routes and connectivity | Reuse the corporate hub, peering/VPN or ExpressRoute, DNS resolver/forwarders, egress firewall and operations runner. Reserve subnets for APIM, ACA and private endpoints. Private endpoints, DNS zones/queries, traffic and any new gateway, resolver or firewall have separate meters. |

**Sizing and network references.** [APIM tiers][apim-tiers] · [Classic APIM VNet integration][apim-net] · [ACA sizing][aca-size] · [ACA scaling][aca-scale] · [Registry tiers][acr] · [Identity-based image pull][acr-pull] · [Key Vault pricing][kv-price]

## 3. Provision manually — data, AI and observability

| Resource and purpose | Lowest-cost suitable sandbox start |
|---|---|
| Azure HorizonDB — authoritative PostgreSQL store | **PostgreSQL 17, one compute pool, one 2-vCore Generation 1 node, HA disabled**. Select the smallest supported processor configuration returned for the subscription and region. Shared durable storage grows automatically. Choose backup retention per the sandbox recovery policy. Create the database, Entra admin and writer private endpoint. This single-node choice accepts downtime. |
| Azure Storage — source and evidence archive | **Standard general-purpose v2, Hot, LRS**, one private Blob container (e.g. `ontology-artifacts`). Disable anonymous access. Use a Blob private endpoint. Set retention for the audit material and avoid lifecycle deletion of evidence needed for replay. Hierarchical namespace is optional for this application archive. |
| Microsoft Foundry resource / Content Understanding — document layout | **Standard S0 Foundry resource** supporting Content Understanding in the selected region. Create the repo's `ontology-fusion-layout-v1` analyzer. Its layout-only extraction is billed by usage. The app sends document bytes and polls for results. The baseline analyzer has no field-extraction or embedding deployment of its own. |
| Azure OpenAI deployment in Foundry — discovery, extraction and chat | **One pay-as-you-go Standard deployment** with strict JSON Schema support on synchronous v1 Chat Completions. For example, evaluate **GPT-5-nano (2025-08-07), Global Standard** if available and permitted, at the smallest offered TPM quota. Microsoft lists retirement on 9 February 2027. Verify current availability, test the strict schema and evaluate an eligible successor before committing to it. Share the Foundry account if its two endpoints and model quota are available. Record the exact deployment name/version. Use regional or data-zone deployment if residency policy requires it. |
| Azure Monitor — telemetry and diagnostics | **One workspace-based Application Insights resource + one shared or new pay-as-you-go Log Analytics workspace**. Set `APPLICATIONINSIGHTS_CONNECTION_STRING` on both apps and each enabled job. Keep request metadata and selected diagnostics, use policy-approved retention and set budget alerts. Avoid fixed commitment tiers for a small sandbox. Verify actual log arrival. |

**Example fixed subtotal.** East US public PAYG, checked 23 November 2026: HorizonDB 2 × $0.18266/vCore-hour × 730 hours = **$266.68**. Developer APIM at $0.0658/hour × 730 = **$48.03**. Basic ACR at $0.1666/day × 30 = **$5.00**. Using unrounded rates, the subtotal is **$319.72 USD/month** before database storage/backup, compute consumption, AI, logs, networking, taxes or optional services. Shared resources change the incremental cost. Price the chosen region, model tokens, document volume, retention, private endpoints and enabled integrations before creation. Use an Azure budget alert and agree a sandbox end date. [HorizonDB quickstart][hdb-start] · [HorizonDB pricing][hdb-pricing] · [Regional database rates][retail] · [Gateway rate][rate-apim] · [Registry rate][rate-acr] · [Model lifecycle][model-life] · [Storage pricing][blob-price] · [Content Understanding billing][cu-price] · [Structured outputs][aoai-json] · [Azure pricing calculator][calculator]

## 4. Network build sheet — private ingress and data endpoints

Infrastructure should return the assigned CIDRs, subnet resource IDs, DNS zones and endpoint NIC IPs. PE means private endpoint. The naming patterns below apply to Azure public cloud. Obtain each actual FQDN and zone mapping from the resource or its private endpoint's DNS configuration.

| Segment | Connectivity to establish |
|---|---|
| APIM gateway | Dedicated classic APIM subnet with NSG, no delegation. Minimum **/29**. Reserve a **/27** if address space permits. Resolve the client-facing APIM gateway hostname to its internal virtual IP from corporate clients and the test runner. Preserve Host/SNI and certificate validation. Provide DNS for other APIM management/developer names only where used. |
| Container Apps environment | Separate dedicated subnet, **/27 minimum**, delegated to `Microsoft.App/environments`. Use an internal load balancer. Create a private DNS zone matching the environment's actual `defaultDomain` with wildcard A record to its static private IP. Link or forward from APIM and the operations network. |
| REST and MCP app ingress | Set **external app ingress inside the internal environment** so APIM can call both apps. APIM connects to each app FQDN on **HTTPS 443**. Target ports behind ingress are **8000** (REST) and **8001** (MCP). Allow the APIM subnet and approved operations CIDRs in app ingress rules. A subscription key is unnecessary for the repository’s gateway routes. A corporate user with network access must still be unable to bypass the gateway. |
| Private endpoint subnet | Use a routable, nondelegated subnet with available IPs. For each service, approve the appropriate subresource, link its zone group, peer/route clients and configure corporate conditional forwarding. Resolve service hostnames from ACA and the operations runner to the intended private addresses. Verify private resolution and reachability before relying on the service. Create HorizonDB with public access disabled from the outset. |
| HorizonDB writer | One private endpoint to the **cluster** with group ID equal to the **cluster name**. Zone `privatelink.horizondb.azure.com`, A record `rw.<cluster-id>.<region>` → writer PE IP. Copy the portal's full writer FQDN `<cluster>.rw.<cluster-id>.<region>.horizondb.azure.com`. Use it on **TCP 5432** with `sslmode=verify-full` and trusted roots. Keep public access disabled. |
| Blob, Foundry and optional vault/registry | Blob group `blob` → `privatelink.blob.core.windows.net`. Foundry group `account` → applicable `privatelink.services.ai.azure.com`, `privatelink.cognitiveservices.azure.com` and `privatelink.openai.azure.com`. Vault group `vault` → `privatelink.vaultcore.azure.net`. Private ACR group `registry` → `privatelink.azurecr.io`, including each regional data endpoint record. All clients use the resource’s normal TLS hostname on 443. Verify the private paths, then disable public network access on private-only resources. |

**Platform traffic.** Allow DNS (UDP/TCP 53) to the designated resolver and maintain its Azure private-zone resolution. Follow the full service-tag/region rules for APIM and ACA. Classic APIM includes management TCP 3443 from `ApiManagement`, probe TCP 6390 from `AzureLoadBalancer`, plus required outbound identity, certificate validation, Azure Storage, SQL and Monitor dependencies. ACA infrastructure needs platform registry/control-plane and identity endpoints in addition to application traffic. Approve service tags or published FQDN rules and check the effective routes/NSGs after applying forced tunnelling. [Classic APIM NSG rules][apim-rules] · [ACA VNet/DNS][aca-vnet] · [ACA firewall dependencies][aca-fw] · [HorizonDB private endpoints][hdb-pe] · [Private DNS zone reference][pe-dns]

## 5. Connection and identity handoff — core paths

Rules below are initiated by the source column. Permit established return traffic. Apply network access and the listed identities independently. Give private operations access only to the release/migration runner and approved operators.

| Source → destination | Protocol and purpose | Identity / expected result |
|---|---|---|
| Corporate client → Entra, then APIM | HTTPS 443 to tenant authority for a v2 token. Gateway paths `/ontology-fusion/v1`, `/ontology-fusion/mcp` and `/.well-known/oauth-protected-resource/ontology-fusion/mcp`. | API audience token, app role and knowledge-base grant. Anonymous MCP discovery must work **from the client network**. Unauthenticated protected methods must return 401. |
| APIM → REST / MCP private app FQDNs | HTTPS 443. Preserve bearer header. Allow MCP POST/GET/DELETE, protocol headers and unbuffered streaming. APIM and apps also need `login.microsoftonline.com` on 443 for OIDC discovery/signing keys. | Backend validates the same tenant/audience. A permitted reader succeeds and an ungranted reader is denied. |
| Build/release runner → registry, ARM and private targets | HTTPS 443 to registry login/data endpoints and `management.azure.com`. Permit approved build mirror or upstream base image, Python wheels and Debian packages on the build network. Private runner also needs the origins and database for probes/migration. | Approved ACR push permission, scoped APIM publication and ACA revision management. The ACA identity pulls by digest with **AcrPull** or, for ABAC registries, **Container Registry Repository Reader**. |
| API / MCP / jobs → Blob, AI and optional vault | HTTPS 443 to issued resource FQDNs. Blob upload/read, CU create/invoke/poll, model `/openai/v1/chat/completions`, and vault secret retrieval where used. | Runtime MI: Blob data permissions scoped to the archive; writer generally **Storage Blob Data Contributor**. **Cognitive Services Content Understanding Reader** to invoke/read, **Cognitive Services Content Understanding Contributor** for the analyzer setup principal, **Cognitive Services OpenAI User** for inference. Vault reader needs **Key Vault Secrets User** for referenced secrets. |
| API / MCP / selected worker / migration runner → HorizonDB writer | TCP 5432, TLS 1.2+, hostname validation. Obtain Entra token for `https://ossrdbms-aad.database.windows.net/.default`. Preserve ACA platform managed-identity access. | Entra DB admin maps MI **object ID** to a PostgreSQL login. Use MI **client ID** for ACA identity selection. Migrator applies schema 002 and graph schema 004. Runtime gets non-owner table grants and RLS as appropriate. Separate graph writer/dispatcher grants by job. |
| Workloads / Azure diagnostics → Azure Monitor | HTTPS 443 to the Application Insights **connection string's regional ingestion endpoint**. Send selected platform diagnostic categories to the workspace. Enable HorizonDB server log diagnostics (`HorizonDBServerLogs`). | Expect an `api_request` trace and a database diagnostic record. Omit bearer headers, bodies, prompts, document passages and reviewer rationale from gateway and operational logs. |

**Application grants.** Assign the API roles `Knowledge.Read`, `Knowledge.Ingest`, `Fact.Approver` and `Ontology.Steward` by duty. Configure `KNOWLEDGE_ACCESS_JSON` and align grants with the deployed release. For restricted sources, put the trusted document grants file on **every** REST, MCP and worker replica at `FUSION_DOCUMENT_ACCESS_FILE`. A mounted configuration or a file in the controlled image is sufficient. [Application settings][repo-env] · [Database grants and preflight][repo-db] · [Role and document policy][repo-visibility] · [Content Understanding roles][cu-rbac] · [Telemetry scope][repo-ops]

## 6. Enable these connections only for the features selected

The core review workflow uses API calls to rebuild the PostgreSQL graph on demand. The following are separately enabled capabilities. Record **enabled**, **deferred** or **blocked** for each. Creating a Fabric capacity or a Search service by itself does not activate IQ in the application.

| Capability / lowest-cost start | Source → destination, protocol, authority and prerequisite |
|---|---|
| Queued projections — one Service Bus namespace/queue and two manual ACA job invocations | Use an existing namespace or **Basic** if an authenticated public endpoint is approved. **Premium** is the minimum for a private endpoint, group `namespace`, zone `privatelink.servicebus.windows.net`. Dispatcher and worker → `<ns>.servicebus.windows.net` on **AMQP/TLS TCP 5671**, Entra on 443. The current SDK path uses native AMQP. Assign queue-scoped **Azure Service Bus Data Sender** / **Data Receiver** respectively. Enable a schedule only after arranging short-lived caller tokens. |
| Foundry IQ — retrieval from an Azure AI Search knowledge base | Prefer an existing permission-enabled Search KB. For dedicated private querying, **Basic, one replica × one partition** is the starting tier. Free lacks an inbound PE. API → `<service>.search.windows.net:443`, group `searchService`, zone `privatelink.search.windows.net`. Map the Fusion KB to its remote KB. Runtime needs Search Index Data Reader and a request-scoped delegated user token for permission trimming. For a supported pushed index, compare **Serverless** consumption where available. Private **source indexing** is a separate Search → source connection with its own identity, approvals and potentially S2+ tier. |
| Web IQ — public web lookup | API MI → `api.microsoft.ai:443`, token for `https://api.microsoft.ai/.default`. A paid subscription, registered Web IQ AppID bound to the calling app/MI, and public egress are required. Web search lists **$7 per 1,000 calls**. Only the separately supplied public query is sent. Leave disabled under private-only egress. |

**Background jobs.** The dispatcher sends outbox events before marking delivery. The worker receives under PeekLock and writes either an RDF archive or the PostgreSQL graph. Grant dispatcher SQL outbox read/update and worker graph writes for its scope. For a first run, invoke `dispatch` then `worker-once --projection postgres` against the same submission. Each invocation needs a fresh **Fusion API-audience bearer**, `Knowledge.Ingest`, scoped grants and the workload MI. [Service Bus authentication][sb-auth] · [Queue tiers][sb-tiers] · [Search tiers][search-tiers] · [Web IQ price][webiq-price]

### Fabric and Microsoft 365 integration choices

| Capability / lowest-cost start | Source → destination, protocol, authority and prerequisite |
|---|---|
| Fabric ontology, OneLake, SQL and Delta | Reuse a paid Fabric capacity/workspace. **F2 pay-as-you-go** is the entry point for the Fabric ontology MCP preview. Create only the required item(s): ontology for semantic queries, Lakehouse for replication/notebook, Warehouse or SQL analytics endpoint for approved views. Pause a dedicated capacity between tests when appropriate. Data storage is billed separately. |
| Fabric Ontology MCP — delegated semantic lookup | API → `api.fabric.microsoft.com:443` using the workspace/item-specific ontology MCP URL. Enable the ontology tenant settings and grant item read/access permissions to the test user. Use delegated user authentication. Discover the item endpoint’s advertised token audience and read tool, confirm its required delegated permissions with the tenant administrator, then set `FABRIC_ONTOLOGY_SCOPE` to match. The separately available Power BI Fabric IQ MCP service is a different connector. |
| OneLake file replication / Fabric SQL | API or job MI → `onelake.dfs.fabric.microsoft.com:443` with storage-audience token, workspace and lakehouse GUIDs, Fabric tenant permission and write access. Files can be promoted via a separate Fabric notebook. The adapter uses the global hostname; for a **workspace-private-endpoint-only** tenant, defer replication until the adapter supports that workspace-specific host. Optional live SQL needs `<issued-host>.datawarehouse.fabric.microsoft.com:1433` (encrypted TDS), MI token for `database.windows.net`, item access and SELECT on the approved view. Supply Microsoft ODBC Driver 18 in the image and the reviewed bindings file. |
| Work IQ — delegated Microsoft 365 content | API → `workiq.svc.cloud.microsoft/mcp` on 443. Reuse an enabled tenant. Pilot with a small allowed group, admin-consented **WorkIQAgent.Ask** and the applicable Copilot credit/spending policy. Enable the integration only after the tenant confirms licensing and billing. |

**On-behalf-of (OBO) token exchange.** Work IQ, Fabric Ontology and permission-trimmed Foundry IQ require the API to exchange the original user's token with the tenant at `login.microsoftonline.com:443`. Provide the confidential app's `ENTRA_API_CLIENT_ID` and vault-backed `ENTRA_OBO_CLIENT_SECRET`. [Service Bus tiers][sb-tiers] · [Search network tiers][search-net] · [Fabric ontology MCP][fabric-mcp] · [OneLake endpoints][onelake] · [Fabric SQL][fabric-sql] · [Work IQ][workiq] · [Web IQ networking][webiq] · [Web IQ price][webiq-price] · [Entra OBO flow][obo]

## 7. Execute and sign off

1. **Agree the order.** Owner and infrastructure confirm the subscription, region, cost centre, expiry date, source ranges and shared services. Check HorizonDB, Content Understanding and model availability, quota and residency. Verify provider registrations including `Microsoft.HorizonDb`. Agree on registry and monitoring egress.
2. **Test the network.** Infrastructure returns the assigned values below. From the actual caller network, test DNS then TLS/TCP to each enabled destination in sections 4–6. Record the source, result and any exception.
3. **Deploy.** The owner and identity/DB admins configure the analyzer, model and DB migrations/grants. Run both ACA apps from the same image digest with `FUSION_CREDENTIAL_MODE=managed`, `FUSION_CANONICAL_BACKEND=postgres` and `FUSION_DATABASE_TARGET=horizondb`. Configure the passwordless writer DSN and deployed service endpoints. Bundle the approved Turtle, profile, shapes, extraction schema and manifest in the image or a read-only mount. Set `FUSION_MCP_RESOURCE_URL` to the gateway URL and `FUSION_MCP_ACCESS=read-only` for reader agents. Publish the REST contract and MCP policies to APIM.
4. **Check access.** From a corporate client, verify APIM `/ontology-fusion/v1/healthz` and MCP discovery. Expect 401 on a protected request without a token and 403 with a valid token lacking the KB grant. Direct REST and MCP origin access must fail from outside the gateway/operations ranges.
5. **Run one document.** From ACA, run `python /app/scripts/check_azure_readiness.py --knowledge-base <kb> --graph`. Run `--graph-writer` separately for the API or worker identity that rebuilds the graph. Through APIM, upload a synthetic PDF, approve the exact extraction digest, query the dated fact and verify its evidence, Blob artifact, DB commit, graph rebuild and a read-only MCP tool. Exercise one dispatch/receive and permitted/denied IQ cases for enabled integrations.
6. **Record acceptance.** Both teams record image and ontology digests, the cost alert owner, connectivity evidence, an Application Insights trace and a workspace diagnostic record. For private monitoring, link both Insights and its workspace to an Azure Monitor Private Link Scope (AMPLS), configure its DNS zones and test ingestion and query before disabling public access. Record only nonsecret results.

| Return in the infrastructure ticket | Assigned values / result |
|---|---|
| Subscription / region / resource group / owner | ________________________________ |
| APIM, ACA, PE and runner subnet IDs / CIDRs | ________________________________ |
| Gateway name and VIP / ACA domain and IP | ________________________________ |
| DNS resolver / private zone links / PE approvals | ________________________________ |
| Core tests / optional paths / exceptions | ________________________________ |
| Identity approver / test owner / evidence ticket | ________________________________ |

Application runbooks (repository access required) · [Azure deployment][repo-deploy] · [REST gateway][repo-rest] · [MCP gateway][repo-mcp] · [Live acceptance][repo-live] · [Private Azure Monitor][monitor-pe] · [Diagnostic settings][diagnostics]

[apim-tiers]: https://learn.microsoft.com/en-us/azure/api-management/api-management-features
[apim-net]: https://learn.microsoft.com/en-us/azure/api-management/api-management-using-with-internal-vnet
[apim-rules]: https://learn.microsoft.com/en-us/azure/api-management/virtual-network-reference
[aca-size]: https://learn.microsoft.com/en-us/azure/container-apps/workload-profiles-overview
[aca-scale]: https://learn.microsoft.com/en-us/azure/container-apps/scale-app
[acr]: https://learn.microsoft.com/en-us/azure/container-registry/container-registry-skus
[acr-pull]: https://learn.microsoft.com/en-us/azure/container-apps/managed-identity-image-pull
[kv-price]: https://azure.microsoft.com/en-us/pricing/details/key-vault/
[hdb-pricing]: https://azure.microsoft.com/en-us/pricing/details/horizondb/
[hdb-start]: https://learn.microsoft.com/en-us/azure/horizondb/configure-maintain/quickstart-create-cluster
[retail]: https://prices.azure.com/api/retail/prices?%24filter=contains%28productName%2C%27HorizonDB%27%29%20and%20armRegionName%20eq%20%27eastus%27
[blob-price]: https://azure.microsoft.com/en-us/pricing/details/storage/blobs/
[cu-price]: https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/pricing-explainer
[aoai-json]: https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs
[calculator]: https://azure.microsoft.com/en-us/pricing/calculator/
[aca-vnet]: https://learn.microsoft.com/en-us/azure/container-apps/vnet-custom
[aca-fw]: https://learn.microsoft.com/en-us/azure/container-apps/firewall-integration
[hdb-pe]: https://learn.microsoft.com/en-us/azure/horizondb/network/concepts-network-private-link
[pe-dns]: https://learn.microsoft.com/en-us/azure/private-link/private-endpoint-dns
[sb-auth]: https://learn.microsoft.com/en-us/azure/service-bus-messaging/authenticate-application
[search-tiers]: https://learn.microsoft.com/en-us/azure/search/search-sku-tier
[sb-tiers]: https://azure.microsoft.com/en-us/pricing/details/service-bus/
[search-net]: https://learn.microsoft.com/en-us/azure/search/search-indexer-howto-access-private
[fabric-mcp]: https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-mcp-server
[onelake]: https://learn.microsoft.com/en-us/fabric/onelake/onelake-access-api
[fabric-sql]: https://learn.microsoft.com/en-us/fabric/data-warehouse/connectivity
[workiq]: https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/mcp/retrieve
[webiq]: https://learn.microsoft.com/en-us/web-iq/resources/faq
[obo]: https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-on-behalf-of-flow
[rate-apim]: https://prices.azure.com/api/retail/prices?%24filter=meterId%20eq%20%2717c7c650-0e4a-4a4f-99d8-412d1ebcb892%27
[rate-acr]: https://prices.azure.com/api/retail/prices?%24filter=meterId%20eq%20%275c9e7a65-5784-494c-9718-7749d4075dd9%27
[model-life]: https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirement-schedule
[webiq-price]: https://learn.microsoft.com/en-us/web-iq/resources/pricing
[monitor-pe]: https://learn.microsoft.com/en-us/azure/azure-monitor/fundamentals/private-link-configure
[diagnostics]: https://learn.microsoft.com/en-us/azure/azure-monitor/data-collection/diagnostic-settings
[repo-env]: https://github.com/deepugun/azure-ontology-fusion/blob/5ac9e6738ca1ad351c915d47b00ef463e2eab0ab/.env.example
[repo-db]: https://github.com/deepugun/azure-ontology-fusion/blob/5ac9e6738ca1ad351c915d47b00ef463e2eab0ab/docs/HORIZONDB_MIGRATION.md
[repo-visibility]: https://github.com/deepugun/azure-ontology-fusion/blob/5ac9e6738ca1ad351c915d47b00ef463e2eab0ab/docs/DOCUMENT_VISIBILITY.md
[repo-ops]: https://github.com/deepugun/azure-ontology-fusion/blob/5ac9e6738ca1ad351c915d47b00ef463e2eab0ab/docs/OPERATIONS.md
[repo-deploy]: https://github.com/deepugun/azure-ontology-fusion/blob/5ac9e6738ca1ad351c915d47b00ef463e2eab0ab/docs/AZURE_DEPLOYMENT.md
[repo-rest]: https://github.com/deepugun/azure-ontology-fusion/blob/5ac9e6738ca1ad351c915d47b00ef463e2eab0ab/docs/APIM_DEPLOYMENT.md
[repo-mcp]: https://github.com/deepugun/azure-ontology-fusion/blob/5ac9e6738ca1ad351c915d47b00ef463e2eab0ab/docs/APIM_MCP.md
[repo-live]: https://github.com/deepugun/azure-ontology-fusion/blob/5ac9e6738ca1ad351c915d47b00ef463e2eab0ab/docs/LIVE_ACCEPTANCE.md

[cu-rbac]: https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/concepts/secure-communications#managed-identities
