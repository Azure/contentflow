@description('Optional: Location for all resources. Default is the resource group location')
param location string = resourceGroup().location

@description('Required: The AI Foundry base name (max 12 characters)')
param aiFoundryBaseName string

@description('Managed Identity that will be given access to the AI Foundry Resource')
param roleAssignedManagedIdentityPrincipalIds string[] = []

@description('Tags for resources')
param tags object = {}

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
    aiModelDeployments: [
      {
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
    ]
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
