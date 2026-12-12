@description('Location for all resources')
param location string = resourceGroup().location

@description('Log Analytics workspace name')
param logAnalyticsWorkspaceName string

@description('Tags for resources')
param tags object = {}

// Use Azure Verified Module for Log Analytics Workspace
module logAnalytics 'br:mcr.microsoft.com/bicep/avm/res/operational-insights/workspace:0.12.0' = {
  params: {
    name: logAnalyticsWorkspaceName
    location: location
    tags: tags
    skuName: 'PerGB2018'
    dataRetention: 30
    // No workload role assignments: telemetry is sent through Application Insights
  }
}

output resourceId string = logAnalytics.outputs.resourceId
output name string = logAnalytics.outputs.name
output logAnalyticsWorkspaceId string = logAnalytics.outputs.logAnalyticsWorkspaceId
@secure()
output primarySharedKey string = logAnalytics.outputs.primarySharedKey
@secure()
output secondarySharedKey string = logAnalytics.outputs.secondarySharedKey
