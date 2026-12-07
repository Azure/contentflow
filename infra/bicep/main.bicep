// ContentFlow - Deployment Template
// Supports both basic (public endpoints) and AI Landing Zone integrated (private endpoints) modes
// Configure via DEPLOYMENT_MODE environment variable: 'basic' (default) or 'ailz-integrated'
targetScope = 'resourceGroup'

// ========== DEPLOYMENT MODE PARAMETERS ==========
@description('Deployment mode: basic (creates all networking) or ailz-integrated (uses existing AI Landing Zone)')
@allowed(['basic', 'ailz-integrated'])
param deploymentMode string

// ========== REQUIRED PARAMETERS ==========
@minLength(1)
@maxLength(64)
@description('Name of the environment that can be used as part of naming resource convention')
param environmentName string

@minLength(1)
@description('Primary location for all resources, defaults to resource group location')
param location string = resourceGroup().location

@description('Location for AI Foundry resources')
param foundryLocation string

@description('ID of the user running the deployment')
param principalId string = ''

// ========== AI LANDING ZONE INTEGRATION PARAMETERS ==========
// Required when deploymentMode = 'ailz-integrated'

@description('Resource ID of existing AI Landing Zone Virtual Network (required for ailz-integrated mode)')
param existingVnetResourceId string = ''

@description('Name of the subnet for private endpoints in AI Landing Zone VNet (default: pe-subnet)')
param privateEndpointSubnetName string = 'pe-subnet'

@description('Name of the subnet for container apps in AI Landing Zone VNet (default: aca-env-subnet)')
param containerAppsSubnetName string = 'aca-env-subnet'

@description('Resource ID of existing Cognitive Services Private DNS Zone (required for ailz-integrated mode)')
param existingCognitiveServicesPrivateDnsZoneId string = ''

@description('Resource ID of existing Blob Storage Private DNS Zone (required for ailz-integrated mode)')
param existingBlobPrivateDnsZoneId string = ''

@description('Resource ID of existing Queue Storage Private DNS Zone (required for ailz-integrated mode)')
param existingQueuePrivateDnsZoneId string = ''

@description('Resource ID of existing Cosmos DB Private DNS Zone (required for ailz-integrated mode)')
param existingCosmosPrivateDnsZoneId string = ''

@description('Resource ID of existing App Config Private DNS Zone (required for ailz-integrated mode)')
param existingAppConfigPrivateDnsZoneId string = ''

@description('Resource ID of existing Container Registry Private DNS Zone (required for ailz-integrated mode)')
param existingAcrPrivateDnsZoneId string = ''

@description('Resource ID of existing Container Apps Environment Private DNS Zone (required for ailz-integrated mode)')
param existingContainerAppsEnvPrivateDnsZoneId string = ''

@description('Resource ID of existing Key Vault Private DNS Zone (optional)')
param existingKeyVaultPrivateDnsZoneId string = ''

@description('Resource ID of existing Log Analytics Workspace from AI Landing Zone (optional, will create new if not provided)')
param existingLogAnalyticsWorkspaceId string = ''

@description('Resource ID of existing App Insights from AI Landing Zone (optional, will create new if not provided)')
param existingAppInsightsId string = ''

// ========== APPLICATION SPECIFIC PARAMETERS ==========
@description('Cosmos DB database name')
param cosmosDbName string = 'contentflow'

@description('Cosmos DB container names to create')
param cosmosDBContainerNames array = [
  {name: 'executor_catalog', partitionKey: '/id'}
  {name: 'pipelines', partitionKey: '/id'}
  {name: 'vaults', partitionKey: '/id'}
  {name: 'pipeline_executions', partitionKey: '/id'}
  {name: 'vault_exec_locks', partitionKey: '/id'}
  {name: 'vault_crawl_checkpoints', partitionKey: '/id'}
  {name: 'vault_executions', partitionKey: '/id'}
]

@description('Name of the blob storage container for documents')
param docsContainerName string = 'content'

@description('API Container App target port')
param apiContainerAppTargetPort int = 8090

@description('Worker Container App target port')
param workerContainerAppTargetPort int = 8099

@description('Enable API service in worker container app - used for health checks')
param workerAPIEnabled bool = true

@description('Queue name for worker tasks')
param workerQueueName string = 'contentflow-execution-requests'

// Images deployed by azd (SERVICE_<NAME>_IMAGE_NAME); empty before the first deployment
@description('Deployed API image')
param apiImageName string = ''

@description('Deployed worker image')
param workerImageName string = ''

@description('Deployed web image')
param webImageName string = ''

// ========== AI MODEL PARAMETERS ==========
// Chat model used by the AI executors. Override per deployment (e.g. `azd env set AI_MODEL_NAME ...`)
// to swap models without code changes.
@description('Chat model deployed for ContentFlow AI executors')
param aiModelName string = 'gpt-6.1-sol'

@description('Version of the chat model')
param aiModelVersion string = '2026-09-29'

@description('Deployment name for the chat model. Defaults to the model name.')
param aiModelDeploymentName string = ''

@description('Deployment SKU for the chat model')
param aiModelSkuName string = 'GlobalStandard'

@description('Chat model deployment capacity (thousands of tokens per minute)')
param aiModelCapacity int = 100

// Models used by Azure Content Understanding analyzers. Override per deployment with the AI_CU_* azd env variables.
@description('Completion model deployed for Content Understanding')
param cuCompletionModelName string = 'gpt-5.2'

@description('Version of the Content Understanding completion model')
param cuCompletionModelVersion string = '2025-12-11'

@description('Deployment name for the Content Understanding completion model. Defaults to the model name.')
param cuCompletionModelDeploymentName string = ''

@description('Deployment SKU for the Content Understanding completion model')
param cuCompletionModelSkuName string = 'GlobalStandard'

@description('Content Understanding completion model capacity (thousands of tokens per minute)')
param cuCompletionModelCapacity int = 100

@description('Embedding model deployed for Content Understanding')
param cuEmbeddingModelName string = 'text-embedding-3-large'

@description('Version of the Content Understanding embedding model')
param cuEmbeddingModelVersion string = '1'

@description('Deployment name for the Content Understanding embedding model. Defaults to the model name.')
param cuEmbeddingModelDeploymentName string = ''

@description('Deployment SKU for the Content Understanding embedding model')
param cuEmbeddingModelSkuName string = 'GlobalStandard'

@description('Content Understanding embedding model capacity (thousands of tokens per minute)')
param cuEmbeddingModelCapacity int = 100

// ========== SECURITY AND GOVERNANCE PARAMETERS ==========
// App registrations are created by the azd preprovision hook (infra/scripts/entra_app_registrations.py).
@description('Microsoft Entra tenant that issues tokens for the API. Defaults to the deployment tenant.')
param entraTenantId string = tenant().tenantId

@description('Client (application) ID of the ContentFlow API app registration')
@minLength(1)
param entraApiClientId string

@description('Client (application) ID of the ContentFlow web single-page app registration')
param entraWebClientId string = ''

@description('Additional client application IDs approved to call the API (e.g. calling workloads), comma-separated')
param authAllowedClientAppIds string = ''

@description('Additional browser origins allowed to call the API, comma-separated (the web app origin is always allowed)')
param apiAdditionalCorsOrigins string = ''

@description('Require an approved pipeline revision before execution')
param pipelineApprovalRequired bool = true

@description('Allow the author of a pipeline revision to approve it (disables separation of duties)')
param pipelineAllowSelfApproval bool = false

@description('Allow pipeline authoring (create, update, approve, delete) through the API')
param pipelineAuthoringEnabled bool = true

@description('Deployment profile: full (API, worker, web, vaults) or api-only (execute-only API surface)')
@allowed(['full', 'api-only'])
param deploymentProfile string = 'full'

@description('Enable zone redundancy for Cosmos DB, Storage and the Container Registry (and the Container Apps environment in AILZ mode)')
param enableZoneRedundancy bool = false

@description('Days to retain execution records and result artifacts (0 keeps them indefinitely)')
@minValue(0)
param executionRetentionDays int = 90

@description('Email address that receives operational alerts (optional)')
param alertEmail string = ''

@description('Enable Key Vault purge protection')
param keyVaultEnablePurgeProtection bool = true

// ========== DEPLOYMENT MODE VALIDATION ==========
var isAILZIntegrated = deploymentMode == 'ailz-integrated'

// Validate required parameters for ailz-integrated mode
#disable-next-line no-unused-vars
var ailzValidation = isAILZIntegrated ? {
  vnetRequired: !empty(existingVnetResourceId) ?? fail('existingVnetResourceId is required for ailz-integrated mode')
  peSubnetRequired: !empty(privateEndpointSubnetName) ?? fail('privateEndpointSubnetName is required for ailz-integrated mode')
  caSubnetRequired: !empty(containerAppsSubnetName) ?? fail('containerAppsSubnetName is required for ailz-integrated mode')
  cognitiveServicesPrivateDnsZoneRequired: !empty(existingCognitiveServicesPrivateDnsZoneId) ?? fail('existingCognitiveServicesPrivateDnsZoneId is required for ailz-integrated mode')
  blobPrivateDnsZoneRequired: !empty(existingBlobPrivateDnsZoneId) ?? fail('existingBlobPrivateDnsZoneId is required for ailz-integrated mode')
  cosmosPrivateDnsZoneRequired: !empty(existingCosmosPrivateDnsZoneId) ?? fail('existingCosmosPrivateDnsZoneId is required for ailz-integrated mode')
  appConfigPrivateDnsZoneRequired: !empty(existingAppConfigPrivateDnsZoneId) ?? fail('existingAppConfigPrivateDnsZoneId is required for ailz-integrated mode')
  acrPrivateDnsZoneRequired: !empty(existingAcrPrivateDnsZoneId) ?? fail('existingAcrPrivateDnsZoneId is required for ailz-integrated mode')
  containerAppsEnvPrivateDnsZoneRequired: !empty(existingContainerAppsEnvPrivateDnsZoneId) ?? fail('existingContainerAppsEnvPrivateDnsZoneId is required for ailz-integrated mode')
  queuePrivateDnsZoneRequired: !empty(existingQueuePrivateDnsZoneId) ?? fail('existingQueuePrivateDnsZoneId is required for ailz-integrated mode')
} : {}

// ========== VARIABLES ==========
var tags = {
  'azd-env-name': environmentName
  application: 'contentflow'
  deploymentMode: deploymentMode
}

var resourceToken = uniqueString(resourceGroup().id, environmentName, location)

// Network configuration based on deployment mode
var networkConfig = isAILZIntegrated ? {
  enablePrivateEndpoints: true
  publicNetworkAccess: 'Disabled'
  vnetResourceId: existingVnetResourceId
  privateEndpointSubnetId: '${existingVnetResourceId}/subnets/${privateEndpointSubnetName}'
  containerAppsSubnetId: '${existingVnetResourceId}/subnets/${containerAppsSubnetName}'
  privateDnsZoneIds: {
    cognitiveServices: existingCognitiveServicesPrivateDnsZoneId
    blob: existingBlobPrivateDnsZoneId
    queue: existingQueuePrivateDnsZoneId
    cosmos: existingCosmosPrivateDnsZoneId
    appConfig: existingAppConfigPrivateDnsZoneId
    acr: existingAcrPrivateDnsZoneId
    keyVault: existingKeyVaultPrivateDnsZoneId
    containerAppsEnv: existingContainerAppsEnvPrivateDnsZoneId
  }
} : {
  enablePrivateEndpoints: false
  publicNetworkAccess: 'Enabled'
}

// Resource names
var userAssignedIdentityName = 'id-${resourceToken}'
var logAnalyticsWorkspaceName = 'log-${resourceToken}'
var appInsightsName = 'appi-${resourceToken}'
var storageAccountName = take('st${resourceToken}', 24)
var cosmosAccountName = 'cosmos-${resourceToken}'
var appConfigStoreName = 'appcs-${resourceToken}'
var containerRegistryName = 'cr${resourceToken}'
var containerAppsEnvironmentName = 'cae-${resourceToken}'
var apiContainerAppName = 'api-${resourceToken}'
var workerContainerAppName = 'worker-${resourceToken}'
var webContainerAppName = 'web-${resourceToken}'
var webIdentityName = 'id-web-${resourceToken}'
var keyVaultName = 'kv-${resourceToken}'

var isFullProfile = deploymentProfile == 'full'
var executionArtifactsPrefix = 'executions'
var deployerPrincipalType = empty(deployer().?userPrincipalName ?? '') ? 'ServicePrincipal' : 'User'

// ========== MODULES DEPLOYMENT =========
// ***************************************

// ========== USER ASSIGNED IDENTITY ==========
module userAssignedIdentity 'modules/user-assigned-identity.bicep' = {
  name: 'userAssignedIdentity-${resourceToken}'
  params: {
    userAssignedIdentityName: userAssignedIdentityName
    location: location
    tags: tags
  }
}

// Dedicated identity for the web front end: it only pulls its image (no data-plane access)
module webIdentity 'modules/user-assigned-identity.bicep' = if (isFullProfile) {
  name: 'webIdentity-${resourceToken}'
  params: {
    userAssignedIdentityName: webIdentityName
    location: location
    tags: tags
  }
}

// ========== OBSERVABILITY ==========
// Use the existing Log Analytics workspace if provided, otherwise create one (both deployment modes)
var shouldCreateLogAnalytics = empty(existingLogAnalyticsWorkspaceId)

module logAnalytics 'modules/log-analytics-ws.bicep' = if (shouldCreateLogAnalytics) {
  name: 'logAnalytics-${resourceToken}'
  params: {
    logAnalyticsWorkspaceName: logAnalyticsWorkspaceName
    location: location
    tags: tags
  }
}

// Workspace ARM resource ID (used by Application Insights, diagnostics, alerts and the Container Apps environment)
var logAnalyticsWorkspaceResourceId = shouldCreateLogAnalytics
  ? resourceId('Microsoft.OperationalInsights/workspaces', logAnalyticsWorkspaceName)
  : existingLogAnalyticsWorkspaceId
var logAnalyticsWorkspaceId = shouldCreateLogAnalytics ? logAnalytics!.outputs.resourceId : existingLogAnalyticsWorkspaceId

// Use existing Application Insights if provided, otherwise create one (both deployment modes)
var shouldCreateAppInsights = empty(existingAppInsightsId)

module appInsights 'modules/app-insights.bicep' = if (shouldCreateAppInsights) {
  name: 'appInsights-${resourceToken}'
  params: {
    appInsightsName: appInsightsName
    location: location
    logAnalyticsResourceId: logAnalyticsWorkspaceId
    roleAssignedManagedIdentityPrincipalIds: [userAssignedIdentity.outputs.principalId]
    tags: tags
  }
}

var appInsightsConnectionString = !empty(existingAppInsightsId) 
  ? reference(existingAppInsightsId, '2020-02-02').ConnectionString 
  : (shouldCreateAppInsights ? appInsights!.outputs.connectionString : '')


// ========== STORAGE ACCOUNT  ==========
// Create new Storage Account, with private endpoint support (if using AILZ integrated mode), 
// or use public endpoints (basic mode)

module storage 'modules/storage.bicep' = {
  name: 'storage-${resourceToken}'
  params: {
    storageAccountName: storageAccountName
    location: location
    docsContainerName: docsContainerName
    roleAssignedManagedIdentityPrincipalIds: [userAssignedIdentity.outputs.principalId]
    enablePrivateEndpoint: isAILZIntegrated
    privateEndpointSubnetId: isAILZIntegrated ? networkConfig.privateEndpointSubnetId : ''
    blobPrivateDnsZoneId: isAILZIntegrated ? networkConfig.privateDnsZoneIds.blob : ''
    queuePrivateDnsZoneId: isAILZIntegrated ? networkConfig.privateDnsZoneIds.queue : ''
    publicNetworkAccess: isAILZIntegrated ? 'Disabled' : 'Enabled'
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    skuName: enableZoneRedundancy ? 'Standard_ZRS' : 'Standard_LRS'
    managementPolicyRules: executionRetentionDays > 0 ? [
      {
        name: 'expire-execution-artifacts'
        enabled: true
        type: 'Lifecycle'
        definition: {
          filters: {
            blobTypes: ['blockBlob']
            prefixMatch: ['${docsContainerName}/${executionArtifactsPrefix}/']
          }
          actions: {
            baseBlob: {
              delete: {
                daysAfterModificationGreaterThan: executionRetentionDays
              }
            }
          }
        }
      }
    ] : []
    tags: tags
  }
}

// ========== STORAGE DNS ZONE GROUPS (EXPLICIT CREATION) ==========
// Create DNS zone groups explicitly to ensure A records are registered in private DNS zones
// Workaround: AVM storage module 0.27.1 does not properly handle privateDnsZoneGroups conditional
// These separate modules create the DNS zone groups after the private endpoints exist
module storageBlobDnsZoneGroup 'modules/private-endpoint-dns-zone-group.bicep' = if (isAILZIntegrated) {
  name: 'storage-blob-dns-zone-group-${resourceToken}'
  params: {
    privateEndpointName: '${storageAccountName}-blob-pe'
    privateDnsZoneId: networkConfig.privateDnsZoneIds.blob
    location: location
  }
  dependsOn: [
    storage
  ]
}

module storageQueueDnsZoneGroup 'modules/private-endpoint-dns-zone-group.bicep' = if (isAILZIntegrated) {
  name: 'storage-queue-dns-zone-group-${resourceToken}'
  params: {
    privateEndpointName: '${storageAccountName}-queue-pe'
    privateDnsZoneId: networkConfig.privateDnsZoneIds.queue
    location: location
  }
  dependsOn: [
    storage
  ]
}


// ========== COSMOS DB ==========
// Create new Cosmos DB account with private endpoint support (if using AILZ integrated mode),
// or use public endpoints (basic mode)

module cosmos 'modules/cosmos.bicep' = {
  name: 'cosmos-${resourceToken}'
  params: {
    location: location
    cosmosAccountName: cosmosAccountName
    cosmosDbName: cosmosDbName
    cosmosDBContainerNames: [for container in cosmosDBContainerNames: union(container,
      container.name == 'pipeline_executions' && executionRetentionDays > 0 ? { defaultTtl: executionRetentionDays * 86400 } : {})]
    cosmosDBDataContributorPrincipalIds: !empty(principalId) ? [userAssignedIdentity.outputs.principalId, principalId] : [userAssignedIdentity.outputs.principalId]
    zoneRedundant: enableZoneRedundancy
    enablePrivateEndpoint: isAILZIntegrated
    privateEndpointSubnetId: isAILZIntegrated ? networkConfig.privateEndpointSubnetId : ''
    cosmosPrivateDnsZoneId: isAILZIntegrated ? networkConfig.privateDnsZoneIds.cosmos : ''
    publicNetworkAccess: isAILZIntegrated ? 'Disabled' : 'Enabled'
    tags: tags
  }
}

// ========== COSMOS DB DNS ZONE GROUP (EXPLICIT CREATION) ==========
// Create DNS zone group explicitly to ensure A records are registered in private DNS zone
// Workaround: AVM cosmos module 0.13.1 does not properly handle privateDnsZoneGroups conditional
// This separate module creates the DNS zone group after the private endpoint exists
module cosmosDnsZoneGroup 'modules/private-endpoint-dns-zone-group.bicep' = if (isAILZIntegrated) {
  name: 'cosmos-dns-zone-group-${resourceToken}'
  params: {
    privateEndpointName: '${cosmosAccountName}-pe'
    privateDnsZoneId: networkConfig.privateDnsZoneIds.cosmos
    location: location
  }
  dependsOn: [
    cosmos
  ]
}

// ========== APP CONFIGURATION ==========
// Create new App Configuration store, with private endpoint support (if using AILZ integrated mode),
// or use public endpoints (basic mode)

module appConfigStore 'modules/app-config-store.bicep' = {
  name: 'appConfig-${resourceToken}'
  params: {
    appConfigStoreName: appConfigStoreName
    location: location
    roleAssignedManagedIdentityPrincipalIds: [userAssignedIdentity.outputs.principalId]
    enablePrivateEndpoint: isAILZIntegrated
    privateEndpointSubnetId: isAILZIntegrated ? networkConfig.privateEndpointSubnetId : ''
    appConfigPrivateDnsZoneId: isAILZIntegrated ? networkConfig.privateDnsZoneIds.appConfig : ''
    publicNetworkAccess: isAILZIntegrated ? 'Disabled' : 'Enabled'
    tags: tags
  }
}

// ========== APP CONFIGURATION DNS ZONE GROUP (EXPLICIT CREATION) ==========
// Create DNS zone group explicitly to ensure A records are registered in private DNS zone
// Workaround: AVM app-configuration module 0.9.2 does not properly handle privateDnsZoneGroups conditional
// This separate module creates the DNS zone group after the private endpoint exists
module appConfigDnsZoneGroup 'modules/private-endpoint-dns-zone-group.bicep' = if (isAILZIntegrated) {
  name: 'appconfig-dns-zone-group-${resourceToken}'
  params: {
    privateEndpointName: '${appConfigStoreName}-pe'
    privateDnsZoneId: networkConfig.privateDnsZoneIds.appConfig
    location: location
  }
  dependsOn: [
    appConfigStore
  ]
}

// ========== APP CONFIGURATION KEYS ==========
// Basic mode: Create keys via Bicep (public access enabled, ARM can access)
// AILZ mode: Skip Bicep creation, keys created via postprovision hook (jumpbox has VNet access)
module appConfigStoreKeys 'modules/app-config-store-keys.bicep' = if (!isAILZIntegrated) {
  name: 'appConfigKeys-${resourceToken}'
  params: {
    appConfigStoreName: appConfigStoreName
    // Prepopulate App Config with required settings
    configurationKeyValues: [
      {
        contentType: 'text/plain'
        name: 'contentflow.common.COSMOS_DB_ENDPOINT'
        value: cosmos!.outputs.cosmosEndpoint
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.common.COSMOS_DB_NAME'
        value: cosmosDbName
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.common.BLOB_STORAGE_ACCOUNT_NAME'
        value: storageAccountName
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.common.BLOB_STORAGE_CONTAINER_NAME'
        value: docsContainerName
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.common.STORAGE_ACCOUNT_WORKER_QUEUE_URL'
        value: storage!.outputs.primaryQueueEndpoint
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.common.STORAGE_WORKER_QUEUE_NAME'
        value: workerQueueName
      }
      // API settings
      {
        contentType: 'text/plain'
        name: 'contentflow.api.API_ENABLED'
        value: 'True'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.api.DEBUG'
        value: 'False'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.api.LOG_LEVEL'
        value: 'INFO'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.api.API_SERVER_HOST'
        value: '0.0.0.0'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.api.API_SERVER_PORT'
        value: '${apiContainerAppTargetPort}'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.api.API_SERVER_WORKERS'
        value: '1'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.api.CORS_ALLOW_CREDENTIALS'
        value: 'false'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.api.CORS_ALLOW_ORIGINS'
        value: join(apiCorsAllowedOrigins, ',')
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.api.WORKER_ENGINE_API_ENDPOINT'
        value: isFullProfile ? 'https://${workerContainerApp!.outputs.fqdn}' : ''
      }
      // Worker settings
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.NUM_PROCESSING_WORKERS'
        value: '4'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.NUM_SOURCE_WORKERS'
        value: '2'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.LOG_LEVEL'
        value: 'INFO'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.DEBUG'
        value: 'false'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.API_ENABLED'
        value: '${workerAPIEnabled}'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.API_HOST'
        value: '0.0.0.0'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.API_PORT'
        value: '${workerContainerAppTargetPort}'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.QUEUE_POLL_INTERVAL_SECONDS'
        value: '5'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.QUEUE_VISIBILITY_TIMEOUT_SECONDS'
        value: '300'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.QUEUE_MAX_MESSAGES'
        value: '32'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.MAX_TASK_RETRIES'
        value: '3'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.TASK_TIMEOUT_SECONDS'
        value: '600'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.DEFAULT_POLLING_INTERVAL_SECONDS'
        value: '60'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.SCHEDULER_SLEEP_INTERVAL_SECONDS'
        value: '5'
      }
      {
        contentType: 'text/plain'
        name: 'contentflow.worker.LOCK_TTL_SECONDS'
        value: '300'
      }
      {
        contentType: 'text/plain'
        name: 'sentinel'
        value: '1'
      }
    ]
  }
  dependsOn: [
    // appConfigStore
  ]
}

// ========== CONTAINER REGISTRY WITH PRIVATE ENDPOINT SUPPORT ==========
// Always create a new Container Registry per workload (Zero Trust / workload isolation)
module containerRegistry 'modules/container-registry.bicep' = {
  name: 'acr-${resourceToken}'
  params: {
    containerRegistryName: containerRegistryName
    location: location
    roleAssignedManagedIdentityPrincipalIds: isFullProfile
      ? [userAssignedIdentity.outputs.principalId, webIdentity!.outputs.principalId]
      : [userAssignedIdentity.outputs.principalId]
    zoneRedundancy: enableZoneRedundancy ? 'Enabled' : 'Disabled'
    enablePrivateEndpoint: isAILZIntegrated
    privateEndpointSubnetId: isAILZIntegrated ? networkConfig.privateEndpointSubnetId : ''
    acrPrivateDnsZoneId: isAILZIntegrated ? networkConfig.privateDnsZoneIds.acr : ''
    publicNetworkAccess: isAILZIntegrated ? 'Disabled' : 'Enabled'
    networkRuleBypassOptions: 'AzureServices'
    tags: tags
  }
}

// ========== ACR DNS ZONE GROUP (EXPLICIT CREATION) ==========
// Create DNS zone group explicitly to ensure A records are registered in private DNS zone
// Workaround: AVM containerregistry module 0.9.3 does not properly handle privateDnsZoneGroups conditional
// This separate module creates the DNS zone group after the private endpoint exists
module acrDnsZoneGroup 'modules/private-endpoint-dns-zone-group.bicep' = if (isAILZIntegrated) {
  name: 'acr-dns-zone-group-${resourceToken}'
  params: {
    privateEndpointName: '${containerRegistryName}-pe'
    privateDnsZoneId: networkConfig.privateDnsZoneIds.acr
    location: location
  }
  dependsOn: [
    containerRegistry
  ]
}

// ========== CONTAINER APPS ENVIRONMENT ==========
// Create new Container Apps Environment, with private endpoint support (if using AILZ integrated mode),
// or use public endpoints (basic mode)

module containerAppsEnvironment 'modules/container-apps-environment.bicep' = {
  name: 'cae-la-${resourceToken}'
  params: {
    containerAppsEnvironmentName: containerAppsEnvironmentName
    // Customer ID and key are read from the workspace resource in both modes (created or existing)
    logAnalyticsWorkspaceId: reference(logAnalyticsWorkspaceResourceId, '2023-09-01').customerId
    logAnalyticsPrimarySharedKey: listKeys(logAnalyticsWorkspaceResourceId, '2023-09-01').primarySharedKey
    userAssignedResourceIds: [userAssignedIdentity.outputs.resourceId]
    location: location
    enablePrivateEndpoint: isAILZIntegrated
    privateEndpointSubnetId: isAILZIntegrated ? networkConfig.containerAppsSubnetId : null
    // caePrivateDnsZoneId: isAILZIntegrated ? networkConfig.privateDnsZoneIds.existingContainerAppsEnvPrivateDnsZoneId : ''
    publicNetworkAccess: isAILZIntegrated ? 'Disabled' : 'Enabled'
    zoneRedundant: enableZoneRedundancy
    tags: tags
  }
  dependsOn: [
    logAnalytics
  ]
}

// ========== AI FOUNDRY HUB AND PROJECT ==========
module aiFoundry 'modules/ai-foundry.bicep' = {
  name: 'aiFoundry-${resourceToken}'
  params: {
    aiFoundryBaseName: substring('aif${resourceToken}', 0, 12)
    roleAssignedManagedIdentityPrincipalIds: [userAssignedIdentity.outputs.principalId]
    location: foundryLocation
    chatModelName: aiModelName
    chatModelVersion: aiModelVersion
    chatModelDeploymentName: aiModelDeploymentName
    chatModelSkuName: aiModelSkuName
    chatModelCapacity: aiModelCapacity
    cuCompletionModelName: cuCompletionModelName
    cuCompletionModelVersion: cuCompletionModelVersion
    cuCompletionModelDeploymentName: cuCompletionModelDeploymentName
    cuCompletionModelSkuName: cuCompletionModelSkuName
    cuCompletionModelCapacity: cuCompletionModelCapacity
    cuEmbeddingModelName: cuEmbeddingModelName
    cuEmbeddingModelVersion: cuEmbeddingModelVersion
    cuEmbeddingModelDeploymentName: cuEmbeddingModelDeploymentName
    cuEmbeddingModelSkuName: cuEmbeddingModelSkuName
    cuEmbeddingModelCapacity: cuEmbeddingModelCapacity
    tags: tags
  }
}

// ========== KEY VAULT (pipeline secrets) ==========
module keyVault 'modules/key-vault.bicep' = {
  name: 'keyVault-${resourceToken}'
  params: {
    keyVaultName: keyVaultName
    location: location
    vaultReaderPrincipalIds: [userAssignedIdentity.outputs.principalId]
    vaultAdminPrincipalId: deployer().objectId
    vaultAdminPrincipalType: deployerPrincipalType
    enablePurgeProtection: keyVaultEnablePurgeProtection
    publicNetworkAccess: isAILZIntegrated ? 'Disabled' : 'Enabled'
    enablePrivateEndpoint: isAILZIntegrated
    privateEndpointSubnetId: isAILZIntegrated ? networkConfig.privateEndpointSubnetId : ''
    privateDnsZoneId: isAILZIntegrated ? networkConfig.privateDnsZoneIds.keyVault : ''
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    tags: tags
  }
}

// ========== ALERTS ==========
module alerts 'modules/alerts.bicep' = {
  name: 'alerts-${resourceToken}'
  params: {
    location: location
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    namePrefix: 'contentflow-${resourceToken}'
    alertEmail: alertEmail
    tags: tags
  }
}

// ========== ACCESS CONTROL SETTINGS ==========
// The web app origin is derived from the environment's default domain (no dependency on the web app)
var webOrigin = 'https://${webContainerAppName}.${containerAppsEnvironment.outputs.defaultDomain}'
var apiCorsAllowedOrigins = concat(
  isFullProfile ? [webOrigin] : [],
  map(filter(split(apiAdditionalCorsOrigins, ','), origin => !empty(trim(origin))), origin => trim(origin))
)
var apiAllowedClientAppIds = join(
  map(filter(concat([entraWebClientId], split(authAllowedClientAppIds, ',')), id => !empty(trim(id))), id => trim(id)),
  ','
)
var entraApiScope = 'api://${entraApiClientId}/user_impersonation'

var apiSecurityEnvironmentVariables = [
  { name: 'ENVIRONMENT', value: 'production' }
  { name: 'AUTH_ENABLED', value: 'true' }
  { name: 'AUTH_TENANT_ID', value: entraTenantId }
  { name: 'AUTH_API_CLIENT_ID', value: entraApiClientId }
  { name: 'AUTH_ALLOWED_CLIENT_APP_IDS', value: apiAllowedClientAppIds }
  { name: 'CORS_ALLOW_ORIGINS', value: join(apiCorsAllowedOrigins, ',') }
  { name: 'PIPELINE_APPROVAL_REQUIRED', value: string(pipelineApprovalRequired) }
  { name: 'PIPELINE_ALLOW_SELF_APPROVAL', value: string(pipelineAllowSelfApproval) }
  { name: 'FEATURE_VAULTS_ENABLED', value: string(isFullProfile) }
  { name: 'FEATURE_PIPELINE_AUTHORING_ENABLED', value: string(pipelineAuthoringEnabled) }
  { name: 'EXECUTION_RESULT_PREFIX', value: executionArtifactsPrefix }
  { name: 'EXECUTION_DRAIN_SECONDS', value: '240' }
]

// ========== AI MODEL SETTINGS FOR API AND WORKER ==========
// Deployment-level model configuration read by the AI executors at runtime
var aiModelEnvironmentVariables = [
  {
    name: 'AZURE_KEY_VAULT_URL'
    value: keyVault.outputs.vaultUri
  }
  {
    name: 'AZURE_OPENAI_ENDPOINT'
    value: aiFoundry.outputs.openAIEndpoint
  }
  {
    name: 'AZURE_OPENAI_DEPLOYMENT_NAME'
    value: aiFoundry.outputs.chatModelDeploymentName
  }
  {
    name: 'AZURE_CONTENT_UNDERSTANDING_ENDPOINT'
    value: aiFoundry.outputs.contentUnderstandingEndpoint
  }
  {
    name: 'AZURE_CONTENT_UNDERSTANDING_COMPLETION_MODEL'
    value: aiFoundry.outputs.cuCompletionModelName
  }
  {
    name: 'AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT'
    value: aiFoundry.outputs.cuCompletionDeploymentName
  }
  {
    name: 'AZURE_CONTENT_UNDERSTANDING_EMBEDDING_MODEL'
    value: aiFoundry.outputs.cuEmbeddingModelName
  }
  {
    name: 'AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT'
    value: aiFoundry.outputs.cuEmbeddingDeploymentName
  }
]

// ========== API CONTAINER APP ==========
module apiContainerApp 'modules/container-app.bicep' = {
  name: 'ca-api-${resourceToken}'
  params: {
    name: apiContainerAppName
    location: containerAppsEnvironment!.outputs.location
    containerAppsEnvId: containerAppsEnvironment!.outputs.resourceId
    containerRegistryServer: containerRegistry.outputs.loginServer
    image: apiImageName
    managedIdentityId: userAssignedIdentity.outputs.resourceId
    targetPort: 8090
    // Browser clients call the API directly; in AILZ mode the environment itself is internal
    externalIngress: true
    corsAllowedOrigins: apiCorsAllowedOrigins
    livenessProbePath: '/healthz'
    readinessProbePath: '/readyz'
    startupProbePath: '/healthz'
    // Graceful drain of in-flight executions on scale-in and revision changes (EXECUTION_DRAIN_SECONDS)
    terminationGracePeriodSeconds: 300
    cpuCores: 2
    memoryInGB: '4Gi'
    minReplicas: 1
    maxReplicas: 2
    environmentVariables: concat([
      {
        name: 'AZURE_APP_CONFIG_ENDPOINT'
        value: appConfigStore!.outputs.endpoint
      }
      {
        name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
        value: appInsightsConnectionString
      }
      {
        name: 'AZURE_CLIENT_ID'
        value: userAssignedIdentity.outputs.clientId
      }
    ], aiModelEnvironmentVariables, apiSecurityEnvironmentVariables)
    tags: union(tags, { 'azd-service-name': 'api' })
  }
  dependsOn: [
    containerRegistry
  ]
}

// ========== WORKER CONTAINER APP ==========
module workerContainerApp 'modules/container-app.bicep' = if (isFullProfile) {
  name: 'ca-worker-${resourceToken}'
  params: {
    name: workerContainerAppName
    location: containerAppsEnvironment!.outputs.location
    containerAppsEnvId: containerAppsEnvironment!.outputs.resourceId
    containerRegistryServer: containerRegistry.outputs.loginServer
    image: workerImageName
    managedIdentityId: userAssignedIdentity.outputs.resourceId
    targetPort: workerContainerAppTargetPort
    // Health/status endpoints are only reachable inside the Container Apps environment
    externalIngress: false
    livenessProbePath: '/health'
    terminationGracePeriodSeconds: 120
    cpuCores: 2
    memoryInGB: '4Gi'
    minReplicas: 1
    maxReplicas: 3
    environmentVariables: concat([
      {
        name: 'AZURE_APP_CONFIG_ENDPOINT'
        value: appConfigStore!.outputs.endpoint
      }
      {
        name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
        value: appInsightsConnectionString
      }
      {
        name: 'AZURE_CLIENT_ID'
        value: userAssignedIdentity.outputs.clientId
      }
    ], aiModelEnvironmentVariables)
    tags: union(tags, { 'azd-service-name': 'worker' })
  }
  dependsOn: [
    containerRegistry
  ]
}

// ========== WEB CONTAINER APP ==========
module webContainerApp 'modules/container-app.bicep' = if (isFullProfile) {
  name: 'ca-web-${resourceToken}'
  params: {
    name: webContainerAppName
    location: containerAppsEnvironment!.outputs.location
    containerAppsEnvId: containerAppsEnvironment!.outputs.resourceId
    containerRegistryServer: containerRegistry.outputs.loginServer
    image: webImageName
    managedIdentityId: webIdentity!.outputs.resourceId
    targetPort: 8080
    externalIngress: true
    livenessProbePath: '/'
    readinessProbePath: '/'
    cpuCores: 1
    memoryInGB: '2Gi'
    minReplicas: 1
    maxReplicas: 1
    // Rendered into /config.js and the nginx Content-Security-Policy at container start
    environmentVariables: [
      { name: 'API_BASE_URL', value: 'https://${apiContainerApp.outputs.fqdn}/api/' }
      { name: 'AUTH_ENABLED', value: 'true' }
      { name: 'ENTRA_TENANT_ID', value: entraTenantId }
      { name: 'ENTRA_CLIENT_ID', value: entraWebClientId }
      { name: 'ENTRA_API_SCOPE', value: entraApiScope }
    ]
    tags: union(tags, { 'azd-service-name': 'web' })
  }
  dependsOn: [
    containerRegistry
  ]
}

// ========== OUTPUTS ==========
output DEPLOYMENT_MODE string = deploymentMode
output AZURE_LOCATION string = location
output AZURE_TENANT_ID string = tenant().tenantId
output AZURE_RESOURCE_GROUP string = resourceGroup().name

// Container Registry outputs
output AZURE_CONTAINER_REGISTRY_ENDPOINT string = containerRegistry.outputs.loginServer
output AZURE_CONTAINER_REGISTRY_NAME string = containerRegistry.outputs.name

// Service endpoints
output API_ENDPOINT string = 'https://${apiContainerApp.outputs.fqdn}'
output WORKER_ENDPOINT string = isFullProfile ? 'https://${workerContainerApp!.outputs.fqdn}' : ''
output WEB_ENDPOINT string = isFullProfile ? 'https://${webContainerApp!.outputs.fqdn}' : ''
output API_CORS_ALLOWED_ORIGINS string = join(apiCorsAllowedOrigins, ',')
output DEPLOYMENT_PROFILE string = deploymentProfile

// Security outputs
output AZURE_KEY_VAULT_NAME string = keyVault.outputs.name
output AZURE_KEY_VAULT_URL string = keyVault.outputs.vaultUri
output ENTRA_API_SCOPE string = entraApiScope

// Resource outputs
output COSMOS_DB_ENDPOINT string = cosmos.outputs.cosmosEndpoint
output COSMOS_DB_NAME string = cosmosDbName
output STORAGE_ACCOUNT_NAME string = storage.outputs.name
output STORAGE_QUEUE_URL string = storage.outputs.primaryQueueEndpoint
output STORAGE_QUEUE_NAME string = workerQueueName
output APP_CONFIG_ENDPOINT string = appConfigStore.outputs.endpoint
output APP_CONFIG_NAME string = appConfigStoreName
output APPLICATIONINSIGHTS_CONNECTION_STRING string = appInsightsConnectionString

// Managed Identity outputs
output MANAGED_IDENTITY_CLIENT_ID string = userAssignedIdentity.outputs.clientId
output MANAGED_IDENTITY_PRINCIPAL_ID string = userAssignedIdentity.outputs.principalId

// AI Foundry outputs
output AZURE_AI_FOUNDRY_LOCATION string = aiFoundry.outputs.location
output AI_PROJECT_NAME string = aiFoundry.outputs.aiProjectName
output AI_SERVICES_NAME string = aiFoundry.outputs.aiServicesName
output AZURE_OPENAI_ENDPOINT string = aiFoundry.outputs.openAIEndpoint
output AZURE_OPENAI_DEPLOYMENT_NAME string = aiFoundry.outputs.chatModelDeploymentName
output AZURE_CONTENT_UNDERSTANDING_ENDPOINT string = aiFoundry.outputs.contentUnderstandingEndpoint
output AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT string = aiFoundry.outputs.cuCompletionDeploymentName
output AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT string = aiFoundry.outputs.cuEmbeddingDeploymentName

// Network outputs
output VNET_RESOURCE_ID string = isAILZIntegrated ? existingVnetResourceId : ''
output PRIVATE_ENDPOINT_SUBNET_ID string = isAILZIntegrated ? networkConfig.privateEndpointSubnetId : ''
output CONTAINER_APPS_SUBNET_ID string = isAILZIntegrated ? networkConfig.containerAppsSubnetId : ''

// Container Apps Environment outputs
// Required by platform team to configure Application Gateway routing to internal CAE:
// - CAE_STATIC_IP: Private IP assigned to the CAE infrastructure, used as Application Gateway backend pool target
// - CAE_DEFAULT_DOMAIN: Dynamic domain suffix for the CAE, used to create the Private DNS Zone and backend HTTPS host headers
output CAE_STATIC_IP string = containerAppsEnvironment.outputs.staticIp
output CAE_DEFAULT_DOMAIN string = containerAppsEnvironment.outputs.defaultDomain
// - RESOURCE_TOKEN: Unique suffix used in all resource names, needed to construct Container App FQDNs for App Gateway backend host headers
output RESOURCE_TOKEN string = resourceToken
