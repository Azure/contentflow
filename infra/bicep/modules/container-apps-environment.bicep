@description('Name of the Container Apps Environment')
param containerAppsEnvironmentName string

@description('Location for all resources')
param location string = resourceGroup().location

@description('Resource ID of the Log Analytics workspace (created or existing) that receives the environment logs')
param logAnalyticsWorkspaceResourceId string

@description('User Assigned Identity resource IDs that will be assigned to the Container Apps Environment')
param userAssignedResourceIds string[]

@description('Container Apps infrastructure subnet (VNet integration). Required for internal environments and zone redundancy.')
param infrastructureSubnetId string = ''

@description('Internal environment: apps are reachable only from the virtual network (private deployments)')
param internal bool = false

@description('Zone redundancy. Requires infrastructureSubnetId; cannot be changed after the environment is created.')
param zoneRedundant bool = false

@description('Tags for resources')
param tags object = {}

// Resolved inside this module so the lookup runs after the workspace exists (ARM evaluates reference()/listKeys()
// on constant resource IDs at the start of the parent deployment)
var workspaceIdParts = split(logAnalyticsWorkspaceResourceId, '/')

resource logAnalyticsWorkspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: workspaceIdParts[8]
  scope: resourceGroup(workspaceIdParts[2], workspaceIdParts[4])
}

// Use Azure Verified Module for Container Apps Environment
module containerAppsEnvironment 'br:mcr.microsoft.com/bicep/avm/res/app/managed-environment:0.11.3' = {
  name: '${deployment().name}.containerAppsEnvironment'
  params: {
    name: containerAppsEnvironmentName
    location: location
    tags: tags
    zoneRedundant: zoneRedundant && !empty(infrastructureSubnetId)
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalyticsWorkspace.properties.customerId
        sharedKey: logAnalyticsWorkspace.listKeys().primarySharedKey
      }
    }
    workloadProfiles: [
      {
        name: 'Consumption'
        workloadProfileType: 'Consumption'
      }
    ]
    platformReservedCidr: '172.17.17.0/24'
    platformReservedDnsIP: '172.17.17.17'
    publicNetworkAccess: internal ? 'Disabled' : 'Enabled'
    internal: internal
    infrastructureSubnetResourceId: empty(infrastructureSubnetId) ? null : infrastructureSubnetId
    managedIdentities: {
      systemAssigned: true
      userAssignedResourceIds: userAssignedResourceIds
    }
    
  }
}

output name string = containerAppsEnvironment.outputs.name
output resourceId string = containerAppsEnvironment.outputs.resourceId
output location string = containerAppsEnvironment.outputs.location
output systemAssignedMIPrincipalId string? = containerAppsEnvironment.outputs.?systemAssignedMIPrincipalId
output defaultDomain string = containerAppsEnvironment.outputs.defaultDomain
output staticIp string = containerAppsEnvironment.outputs.staticIp
output domainVerificationId string = containerAppsEnvironment.outputs.domainVerificationId
