targetScope = 'resourceGroup'

@description('Existing API Management instance in this resource group.')
param apimName string

@description('Existing Azure Container App that hosts the live Streamable HTTP MCP server.')
param mcpAppName string

param mcpAppResourceGroup string = resourceGroup().name

@description('Tenant UUID expected by the MCP server.')
@minLength(36)
@maxLength(36)
param tenantId string

@description('Exact Entra API audience, matching ENTRA_API_AUDIENCE on the MCP server.')
@minLength(1)
param apiAudience string

@description('Optional existing gateway custom domain, hostname only. Defaults to the APIM gateway URL.')
param publicGatewayHost string = ''

resource apim 'Microsoft.ApiManagement/service@2024-05-01' existing = {
  name: apimName
}
resource mcpApp 'Microsoft.App/containerApps@2024-03-01' existing = {
  name: mcpAppName
  scope: resourceGroup(mcpAppResourceGroup)
}

var publicOrigin = empty(publicGatewayHost) ? apim.properties.gatewayUrl : 'https://${publicGatewayHost}'
var transportPath = 'ontology-fusion/mcp'
var discoveryPath = '.well-known/oauth-protected-resource/${transportPath}'
var backendOrigin = 'https://${mcpApp.properties.configuration.ingress.fqdn}'
var values = {
  'fusion-mcp-tenant': tenantId
  'fusion-mcp-audience': apiAudience
  'fusion-mcp-discovery': '${publicOrigin}/${discoveryPath}'
}

resource settings 'Microsoft.ApiManagement/service/namedValues@2024-05-01' = [for key in ['fusion-mcp-tenant', 'fusion-mcp-audience', 'fusion-mcp-discovery']: {
  parent: apim
  name: key
  properties: {
    displayName: key
    value: values[key]
    secret: false
  }
}]

resource mcpBackend 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'ontology-fusion-mcp-backend'
  properties: {
    protocol: 'http'
    url: backendOrigin
    tls: {
      validateCertificateName: true
      validateCertificateChain: true
    }
  }
}

resource transport 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'ontology-fusion-mcp'
  properties: {
    displayName: 'Ontology Fusion MCP'
    path: transportPath
    serviceUrl: backendOrigin
    protocols: ['https']
    subscriptionRequired: false
  }
}
resource transportOps 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = [for verb in ['POST', 'GET', 'DELETE']: {
  parent: transport
  name: toLower(verb)
  properties: {
    displayName: 'MCP ${verb}'
    method: verb
    urlTemplate: '/'
  }
  dependsOn: [transportPolicy]
}]
resource transportPolicy 'Microsoft.ApiManagement/service/apis/policies@2024-05-01' = {
  parent: transport
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: loadTextContent('./mcp-transport-policy.xml')
  }
  dependsOn: [settings, mcpBackend]
}

resource discovery 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'ontology-fusion-mcp-discovery'
  properties: {
    displayName: 'Ontology Fusion MCP resource metadata'
    path: discoveryPath
    serviceUrl: backendOrigin
    protocols: ['https']
    subscriptionRequired: false
  }
}
resource discover 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = {
  parent: discovery
  name: 'get-resource-metadata'
  properties: {
    displayName: 'Discover the protected MCP resource'
    method: 'GET'
    urlTemplate: '/'
  }
  dependsOn: [discoveryPolicy]
}
resource discoveryPolicy 'Microsoft.ApiManagement/service/apis/policies@2024-05-01' = {
  parent: discovery
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: loadTextContent('./mcp-discovery-policy.xml')
  }
  dependsOn: [mcpBackend]
}

output mcpUrl string = '${publicOrigin}/${transportPath}'
output metadataUrl string = '${publicOrigin}/${discoveryPath}'
