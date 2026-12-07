// Key Vault for pipeline secrets
// Executor settings reference secrets as ${keyvault:<secret-name>}; they are resolved at run time
// with the workload's managed identity, so pipeline definitions never contain credentials.

@description('Key Vault name')
param keyVaultName string

@description('Location for the Key Vault')
param location string = resourceGroup().location

@description('Principal IDs of workload identities that read secrets (Key Vault Secrets User)')
param vaultReaderPrincipalIds string[] = []

@description('Principal ID of the deploying user or service principal (Key Vault Secrets Officer). Empty to skip.')
param vaultAdminPrincipalId string = ''

@description('Principal type of vaultAdminPrincipalId')
@allowed(['User', 'ServicePrincipal'])
param vaultAdminPrincipalType string = 'User'

@description('Enable purge protection (recommended for production; prevents purging deleted vaults for the retention period)')
param enablePurgeProtection bool = true

@description('Public network access')
@allowed(['Enabled', 'Disabled'])
param publicNetworkAccess string = 'Enabled'

@description('Create a private endpoint (AILZ integrated mode)')
param enablePrivateEndpoint bool = false

@description('Subnet for the private endpoint')
param privateEndpointSubnetId string = ''

@description('Key Vault private DNS zone (privatelink.vaultcore.azure.net)')
param privateDnsZoneId string = ''

@description('Log Analytics workspace resource ID for audit logs')
param logAnalyticsWorkspaceId string = ''

@description('Tags for resources')
param tags object = {}

var keyVaultSecretsUserRoleId = '4633458b-17de-408a-b874-0445c86b69e6'
var keyVaultSecretsOfficerRoleId = 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'

resource keyVault 'Microsoft.KeyVault/vaults@2024-11-01' = {
  name: keyVaultName
  location: location
  tags: tags
  properties: {
    tenantId: tenant().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 90
    enablePurgeProtection: enablePurgeProtection ? true : null
    publicNetworkAccess: publicNetworkAccess
    networkAcls: {
      bypass: 'AzureServices'
      defaultAction: publicNetworkAccess == 'Disabled' ? 'Deny' : 'Allow'
    }
  }
}

resource vaultReaders 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for principalId in vaultReaderPrincipalIds: {
    name: guid(keyVault.id, principalId, keyVaultSecretsUserRoleId)
    scope: keyVault
    properties: {
      principalId: principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUserRoleId)
    }
  }
]

resource vaultAdmin 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(vaultAdminPrincipalId)) {
  name: guid(keyVault.id, vaultAdminPrincipalId, keyVaultSecretsOfficerRoleId)
  scope: keyVault
  properties: {
    principalId: vaultAdminPrincipalId
    principalType: vaultAdminPrincipalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsOfficerRoleId)
  }
}

resource privateEndpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = if (enablePrivateEndpoint) {
  name: '${keyVaultName}-pe'
  location: location
  tags: tags
  properties: {
    subnet: {
      id: privateEndpointSubnetId
    }
    privateLinkServiceConnections: [
      {
        name: '${keyVaultName}-plsc'
        properties: {
          privateLinkServiceId: keyVault.id
          groupIds: ['vault']
        }
      }
    ]
  }
}

resource privateDnsZoneGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = if (enablePrivateEndpoint && !empty(privateDnsZoneId)) {
  parent: privateEndpoint
  name: 'vault-dns-zone-group'
  properties: {
    privateDnsZoneConfigs: [
      {
        name: 'vault-config'
        properties: {
          privateDnsZoneId: privateDnsZoneId
        }
      }
    ]
  }
}

resource diagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (!empty(logAnalyticsWorkspaceId)) {
  name: 'audit'
  scope: keyVault
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [
      {
        categoryGroup: 'audit'
        enabled: true
      }
    ]
  }
}

output name string = keyVault.name
output resourceId string = keyVault.id
output vaultUri string = keyVault.properties.vaultUri
