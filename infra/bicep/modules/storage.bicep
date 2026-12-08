// Storage Account Module
// Private deployments disable public network access; private endpoints are created by main.bicep

@description('Location for all resources')
param location string = resourceGroup().location

@description('Storage account name')
param storageAccountName string

@description('Storage account SKU name')
@allowed([
  'Standard_LRS'
  'Standard_GRS'
  'Standard_RAGRS'
  'Standard_ZRS'
  'Premium_LRS'
  'Premium_ZRS'
])
param skuName string = 'Standard_LRS'

@description('Container name for documents')
param docsContainerName string

@description('Managed identities that will be given access to the storage account')
param roleAssignedManagedIdentityPrincipalIds array

@description('Public network access setting')
@allowed(['Enabled', 'Disabled'])
param publicNetworkAccess string = 'Disabled'

@description('Log Analytics Workspace ID for diagnostic settings')
param logAnalyticsWorkspaceId string = ''

@description('Lifecycle management rules (e.g. retention of execution result artifacts)')
param managementPolicyRules array = []

@description('Tags for resources')
param tags object = {}


var blobRoleAssignments array = [for principalId in roleAssignedManagedIdentityPrincipalIds: {
          principalId: principalId
          principalType: 'ServicePrincipal'
          roleDefinitionIdOrName: 'Storage Blob Data Contributor'        
        }
      ]

var queueRoleAssignments array = [for principalId in roleAssignedManagedIdentityPrincipalIds: {
          principalId: principalId
          principalType: 'ServicePrincipal'
          roleDefinitionIdOrName: 'Storage Queue Data Contributor'        
        }
      ]

var deployerRoleAssignments = [
    {
      principalId: deployer().objectId
      principalType: empty(deployer().?userPrincipalName ?? '') ? 'ServicePrincipal' : 'User'
      roleDefinitionIdOrName: 'Storage Blob Data Contributor'        
    }
    {
      principalId: deployer().objectId
      principalType: empty(deployer().?userPrincipalName ?? '') ? 'ServicePrincipal' : 'User'
      roleDefinitionIdOrName: 'Storage Queue Data Contributor'        
    }
  ]


// Use Azure Verified Module for Storage Account
module storageAccount 'br/public:avm/res/storage/storage-account:0.27.1' = {
  name: '${deployment().name}.storageAccount'
  params: {
    // Required parameters
    name: storageAccountName
    // Non-required parameters
    location: location
    kind: 'StorageV2'
    skuName: skuName
    accessTier: 'Hot'
    diagnosticSettings: [
      {
        workspaceResourceId: logAnalyticsWorkspaceId
      }
    ]
    allowSharedKeyAccess: false
    enableHierarchicalNamespace: false
    publicNetworkAccess: publicNetworkAccess
    networkAcls: {
      defaultAction: publicNetworkAccess == 'Disabled' ? 'Deny' : 'Allow'
      bypass: 'AzureServices'
      ipRules: []
      virtualNetworkRules: []
    }
    blobServices: {
      automaticSnapshotPolicyEnabled: true
      deleteRetentionPolicyDays: 7
      deleteRetentionPolicyEnabled: true
      containerDeleteRetentionPolicyDays: 7
      containerDeleteRetentionPolicyEnabled: true
      containers: [
        {
          name: docsContainerName
          publicAccess: 'None'
        }
      ]
    }
    managementPolicyRules: empty(managementPolicyRules) ? null : managementPolicyRules
    queueServices: {
      queues: [
        {
          name: 'contentflow-execution-requests'
          metadata: {}
        }
      ]
    }
    // Data-plane roles only: the workload identity has no management-plane access to the account
    roleAssignments: concat(
      blobRoleAssignments,
      queueRoleAssignments,
      deployerRoleAssignments
    )
    tags: tags
  }
}

// Outputs
output resourceId string = storageAccount.outputs.resourceId
output name string = storageAccount.outputs.name
output primaryBlobEndpoint string = storageAccount.outputs.primaryBlobEndpoint
output primaryQueueEndpoint string = 'https://${storageAccount.outputs.name}.queue.${environment().suffixes.storage}/'
