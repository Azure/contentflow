// Azure Container Registry (one per workload).
// Private deployments use Premium with a private endpoint for image pulls. Public network access can be disabled for a
// fully private registry; ACR Tasks that authenticate with the registry's system-assigned identity then reach it
// through the tasks network-bypass policy.

@description('Name of the Container Registry')
param containerRegistryName string

@description('Location for the registry')
param location string = resourceGroup().location

@description('Registry SKU. Private access and zone redundancy require Premium (applied automatically).')
@allowed([
  'Basic'
  'Standard'
  'Premium'
])
param sku string = 'Standard'

@description('Public network access. Disabled for private deployments.')
@allowed(['Enabled', 'Disabled'])
param publicNetworkAccess string = 'Enabled'

@description('Allow ACR Tasks that use the registry\'s system-assigned identity to bypass the registry network rules')
param allowTasksNetworkBypass bool = false

@description('Zone redundancy for the registry')
@allowed(['Enabled', 'Disabled'])
param zoneRedundancy string = 'Disabled'

@description('Managed identities that pull images (AcrPull)')
param roleAssignedManagedIdentityPrincipalIds string[]

@description('Tags for resources')
param tags object = {}

var isPrivate = publicNetworkAccess == 'Disabled'
var effectiveSku = isPrivate || zoneRedundancy == 'Enabled' ? 'Premium' : sku
var isPremium = effectiveSku == 'Premium'
var acrPullRoleDefinitionId = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')

resource registry 'Microsoft.ContainerRegistry/registries@2025-11-01' = {
  name: containerRegistryName
  location: location
  tags: tags
  sku: {
    name: effectiveSku
  }
  properties: {
    adminUserEnabled: false
    anonymousPullEnabled: false
    dataEndpointEnabled: false
    publicNetworkAccess: publicNetworkAccess
    networkRuleBypassOptions: 'AzureServices'
    networkRuleBypassAllowedForTasks: allowTasksNetworkBypass
    networkRuleSet: isPremium ? {
      defaultAction: isPrivate ? 'Deny' : 'Allow'
    } : null
    zoneRedundancy: zoneRedundancy
    policies: {
      azureADAuthenticationAsArmPolicy: {
        status: 'enabled'
      }
      exportPolicy: isPremium ? {
        status: 'enabled'
      } : null
      quarantinePolicy: isPremium ? {
        status: 'disabled'
      } : null
      trustPolicy: isPremium ? {
        type: 'Notary'
        status: 'disabled'
      } : null
      retentionPolicy: isPremium ? {
        days: 7
        status: 'disabled'
      } : null
    }
  }
}

// Workload identities only pull images; pushes are performed by the deploying identity
resource acrPullAssignments 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for principalId in roleAssignedManagedIdentityPrincipalIds: {
    name: guid(registry.id, principalId, acrPullRoleDefinitionId)
    scope: registry
    properties: {
      principalId: principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: acrPullRoleDefinitionId
    }
  }
]

output name string = registry.name
output loginServer string = registry.properties.loginServer
output resourceId string = registry.id
