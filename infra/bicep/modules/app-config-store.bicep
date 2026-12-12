@description('Location for all resources')
param location string = resourceGroup().location

@description('App Configuration Store name')
param appConfigStoreName string

@description('Managed Identity that will be given access to the App Configuration Store')
param roleAssignedManagedIdentityPrincipalIds string[]

@description('Public network access (Disabled for private deployments; private endpoints are created by main.bicep)')
@allowed(['Enabled', 'Disabled'])
param publicNetworkAccess string = 'Disabled'

@description('Tags for resources')
param tags object = {}

// Create list of role assignments for the managed identities
var roleAssignments = [
    for principalId in roleAssignedManagedIdentityPrincipalIds: {
      principalId: principalId
      principalType: 'ServicePrincipal'
      roleDefinitionIdOrName: 'App Configuration Data Reader'        
    }
  ]

var deployerRoleAssignments = [
    {
      principalId: deployer().objectId
      principalType: empty(deployer().?userPrincipalName ?? '') ? 'ServicePrincipal' : 'User'
      roleDefinitionIdOrName: 'App Configuration Data Owner'        
    }
  ]

// Use Azure Verified Module for Config Store
module appConfigStore 'br/public:avm/res/app-configuration/configuration-store:0.9.2' = {
  name: '${deployment().name}-appConfigStore'
  params: {
    name: appConfigStoreName
    location: location
    tags: tags
    sku: 'Standard'
    createMode: 'Default'
    disableLocalAuth: false
    // Pass-through: ARM data access uses the caller's data-plane roles. Private link delegation lets deployments that
    // run through an Azure Resource Manager private link manage key-values of a store without public access
    dataPlaneProxy: {
      authenticationMode: 'Pass-through'
      privateLinkDelegation: publicNetworkAccess == 'Disabled' ? 'Enabled' : 'Disabled'
    }
    enablePurgeProtection: false
    softDeleteRetentionInDays: 1
    roleAssignments: concat(roleAssignments, deployerRoleAssignments)
    publicNetworkAccess: publicNetworkAccess
  }
}

output endpoint string = appConfigStore.outputs.endpoint
output resourceId string = appConfigStore.outputs.resourceId
output name string = appConfigStore.outputs.name
