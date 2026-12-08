@description('Optional: Location for all resources. Default is the resource group location')
param location string = resourceGroup().location

@description('Required: The AI Foundry base name (max 12 characters)')
param aiFoundryBaseName string

@description('Managed Identity that will be given access to the AI Foundry Resource')
param roleAssignedManagedIdentityPrincipalIds string[] = []

@description('Tags for resources')
param tags object = {}

@description('Subnet for the AI Foundry private endpoint. Empty keeps public network access (basic mode).')
param privateEndpointSubnetId string = ''

@description('Private DNS zone IDs for the AI Foundry private endpoint: cognitiveServices, openAi, aiServices')
param privateDnsZoneIds object = {}

@description('Chat model used by ContentFlow AI executors')
@minLength(1)
param chatModelName string = 'gpt-6.1-sol'

@description('Version of the chat model')
@minLength(1)
param chatModelVersion string = '2026-09-29'

@description('Deployment name for the chat model. Defaults to the model name.')
param chatModelDeploymentName string = ''

@description('Deployment SKU for the chat model')
param chatModelSkuName string = 'GlobalStandard'

@description('Chat model deployment capacity (thousands of tokens per minute)')
@minValue(1)
param chatModelCapacity int = 100

var effectiveChatModelDeploymentName = empty(chatModelDeploymentName) ? chatModelName : chatModelDeploymentName

// Content Understanding models (completion + embedding)
@description('Completion model used by Content Understanding analyzers')
@minLength(1)
param cuCompletionModelName string = 'gpt-5.2'

@description('Version of the Content Understanding completion model')
@minLength(1)
param cuCompletionModelVersion string = '2025-12-11'

@description('Deployment name for the Content Understanding completion model. Defaults to the model name.')
param cuCompletionModelDeploymentName string = ''

@description('Deployment SKU for the Content Understanding completion model')
param cuCompletionModelSkuName string = 'GlobalStandard'

@description('Content Understanding completion model capacity (thousands of tokens per minute)')
@minValue(1)
param cuCompletionModelCapacity int = 100

@description('Embedding model used by Content Understanding analyzers')
@minLength(1)
param cuEmbeddingModelName string = 'text-embedding-3-large'

@description('Version of the Content Understanding embedding model')
@minLength(1)
param cuEmbeddingModelVersion string = '1'

@description('Deployment name for the Content Understanding embedding model. Defaults to the model name.')
param cuEmbeddingModelDeploymentName string = ''

@description('Deployment SKU for the Content Understanding embedding model')
param cuEmbeddingModelSkuName string = 'GlobalStandard'

@description('Content Understanding embedding model capacity (thousands of tokens per minute)')
@minValue(1)
param cuEmbeddingModelCapacity int = 100

var effectiveCuCompletionDeploymentName = empty(cuCompletionModelDeploymentName) ? cuCompletionModelName : cuCompletionModelDeploymentName
var effectiveCuEmbeddingDeploymentName = empty(cuEmbeddingModelDeploymentName) ? cuEmbeddingModelName : cuEmbeddingModelDeploymentName

var chatModelDeployment = {
  model: {
    format: 'OpenAI'
    name: chatModelName
    version: chatModelVersion
  }
  name: effectiveChatModelDeploymentName
  sku: {
    capacity: chatModelCapacity
    name: chatModelSkuName
  }
}

var cuCompletionModelDeployment = {
  model: {
    format: 'OpenAI'
    name: cuCompletionModelName
    version: cuCompletionModelVersion
  }
  name: effectiveCuCompletionDeploymentName
  sku: {
    capacity: cuCompletionModelCapacity
    name: cuCompletionModelSkuName
  }
}

var cuEmbeddingModelDeployment = {
  model: {
    format: 'OpenAI'
    name: cuEmbeddingModelName
    version: cuEmbeddingModelVersion
  }
  name: effectiveCuEmbeddingDeploymentName
  sku: {
    capacity: cuEmbeddingModelCapacity
    name: cuEmbeddingModelSkuName
  }
}

// Skip the Content Understanding completion deployment if it shares the chat model's deployment
var modelDeployments = concat(
  [chatModelDeployment],
  effectiveCuCompletionDeploymentName == effectiveChatModelDeploymentName ? [] : [cuCompletionModelDeployment],
  [cuEmbeddingModelDeployment]
)

// Ensure unique role assignments
var uniqueRoleAssignmentManagedIdentities = union(roleAssignedManagedIdentityPrincipalIds, roleAssignedManagedIdentityPrincipalIds)

module aiFoundry 'br/public:avm/ptn/ai-ml/ai-foundry:0.5.0' = {
  params: {
    // Required parameters
    baseName: aiFoundryBaseName
    location: location
    tags: tags
    // Non-required parameters
    aiFoundryConfiguration: {
      // accountName: '<accountName>'
      allowProjectManagement: true
      createCapabilityHosts: false
      disableLocalAuth: true
      location: location
      // Private networking disables public network access on the account
      networking: empty(privateEndpointSubnetId) ? null : {
        cognitiveServicesPrivateDnsZoneResourceId: privateDnsZoneIds.cognitiveServices
        openAiPrivateDnsZoneResourceId: privateDnsZoneIds.openAi
        aiServicesPrivateDnsZoneResourceId: privateDnsZoneIds.aiServices
      }
      project: {
        desc: 'AI Foundry project for ContentFlow Solution Accelerator'
        displayName: 'ContentFlow'
        name: 'contentflow-project'
      }
      roleAssignments: [
          for principalId in uniqueRoleAssignmentManagedIdentities: {
            principalId: principalId
            principalType: 'ServicePrincipal'
            roleDefinitionIdOrName: '53ca6127-db72-4b80-b1b0-d745d6d5456d' // 'Azure AI User'
          }
        ]
      sku: 'S0'
    }
    aiModelDeployments: modelDeployments
    // aiSearchConfiguration: {
    //   name: '<name>'
    //   privateDnsZoneResourceId: '<privateDnsZoneResourceId>'
    //   roleAssignments: [
    //     {
    //       principalId: '<principalId>'
    //       principalType: 'ServicePrincipal'
    //       roleDefinitionIdOrName: 'Search Index Data Contributor'
    //     }
    //   ]
    // }
    // // baseUniqueName: '<baseUniqueName>'
    // cosmosDbConfiguration: {
    //   name: '<name>'
    //   privateDnsZoneResourceId: '<privateDnsZoneResourceId>'
    //   roleAssignments: [
    //     {
    //       principalId: '<principalId>'
    //       principalType: 'ServicePrincipal'
    //       roleDefinitionIdOrName: 'Cosmos DB Account Reader Role'
    //     }
    //   ]
    // }
    includeAssociatedResources: false
    privateEndpointSubnetResourceId: empty(privateEndpointSubnetId) ? null : privateEndpointSubnetId
    // keyVaultConfiguration: {
    //   name: '<name>'
    //   privateDnsZoneResourceId: '<privateDnsZoneResourceId>'
    //   roleAssignments: [
    //     {
    //       principalId: '<principalId>'
    //       principalType: 'ServicePrincipal'
    //       roleDefinitionIdOrName: 'Key Vault Secrets User'
    //     }
    //   ]
    // }
  }
}


output aiProjectName string = aiFoundry.outputs.aiProjectName
output aiServicesName string = aiFoundry.outputs.aiServicesName
output location string = location
output chatModelDeploymentName string = effectiveChatModelDeploymentName
// The AVM module sets the account's custom subdomain to its name
output openAIEndpoint string = 'https://${aiFoundry.outputs.aiServicesName}.openai.azure.com/'
output contentUnderstandingEndpoint string = 'https://${aiFoundry.outputs.aiServicesName}.services.ai.azure.com/'
output cuCompletionModelName string = cuCompletionModelName
output cuCompletionDeploymentName string = effectiveCuCompletionDeploymentName
output cuEmbeddingModelName string = cuEmbeddingModelName
output cuEmbeddingDeploymentName string = effectiveCuEmbeddingDeploymentName
