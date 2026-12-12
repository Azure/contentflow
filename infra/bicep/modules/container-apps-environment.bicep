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

// Use Azure Verified Module for Container Apps Environment
module containerAppsEnvironment 'br:mcr.microsoft.com/bicep/avm/res/app/managed-environment:0.11.3' = {
  name: '${deployment().name}.containerAppsEnvironment'
  params: {
    name: containerAppsEnvironmentName
    location: location
    tags: tags
    zoneRedundant: zoneRedundant && !empty(infrastructureSubnetId)
    // Logs flow through Azure Monitor diagnostic settings (Entra-authenticated). The log-analytics destination
    // ingests with the workspace shared key, which fails when local authentication is disabled on the workspace.
    appLogsConfiguration: {
      destination: 'azure-monitor'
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

resource managedEnvironment 'Microsoft.App/managedEnvironments@2025-01-01' existing = {
  name: containerAppsEnvironmentName
}

// Console and system logs of the apps and jobs (ContainerAppConsoleLogs / ContainerAppSystemLogs tables)
resource environmentLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'container-apps-logs'
  scope: managedEnvironment
  properties: {
    workspaceId: logAnalyticsWorkspaceResourceId
    logs: [
      {
        categoryGroup: 'allLogs'
        enabled: true
      }
    ]
    metrics: [
      {
        category: 'AllMetrics'
        enabled: true
      }
    ]
  }
  dependsOn: [
    containerAppsEnvironment
  ]
}

output name string = containerAppsEnvironment.outputs.name
output resourceId string = containerAppsEnvironment.outputs.resourceId
output location string = containerAppsEnvironment.outputs.location
output systemAssignedMIPrincipalId string? = containerAppsEnvironment.outputs.?systemAssignedMIPrincipalId
output defaultDomain string = containerAppsEnvironment.outputs.defaultDomain
output staticIp string = containerAppsEnvironment.outputs.staticIp
output domainVerificationId string = containerAppsEnvironment.outputs.domainVerificationId
