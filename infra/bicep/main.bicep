// ContentFlow - Deployment Template
// Deployment modes (DEPLOYMENT_MODE):
//   basic   - public service endpoints protected by Entra ID, RBAC and Container Apps authentication
//   private - workload virtual network (created or existing), private endpoints for every PaaS dependency,
//             an internal Container Apps environment, and a hub network that is created (Bastion + jumpbox)
//             or reused (existing Azure Landing Zone hub: peering and central private DNS zones)
targetScope = 'resourceGroup'

// ========== DEPLOYMENT MODE PARAMETERS ==========
@description('Deployment mode: basic (public endpoints) or private (private networking)')
@allowed(['basic', 'private'])
param deploymentMode string = 'basic'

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

// ========== WORKLOAD NETWORK PARAMETERS ==========
// Used by private mode, and by basic mode when zone redundancy is enabled (a zone-redundant
// Container Apps environment needs a virtual network; it stays externally reachable in basic mode).
// An existing virtual network must be in the deployment subscription and region.

@description('Existing workload virtual network resource ID. Empty creates a virtual network.')
param existingVnetResourceId string = ''

@description('Create the ContentFlow subnets in the existing virtual network (false: they must already exist)')
param createSubnetsInExistingVnet bool = false

@description('Address space of the created workload virtual network')
param vnetAddressPrefix string = '10.20.0.0/22'

@description('Container Apps environment infrastructure subnet name')
param containerAppsSubnetName string = 'snet-container-apps'

@description('Container Apps subnet prefix (at least /27, delegated to Microsoft.App/environments)')
param containerAppsSubnetPrefix string = '10.20.0.0/23'

@description('Private endpoint subnet name (private mode)')
param privateEndpointSubnetName string = 'snet-private-endpoints'

@description('Private endpoint subnet prefix (private mode)')
param privateEndpointSubnetPrefix string = '10.20.2.0/24'

@description('Custom DNS servers for the created workload virtual network, comma-separated (for example the hub DNS resolver). Empty uses Azure DNS.')
param vnetDnsServers string = ''

// ========== HUB NETWORK PARAMETERS (private mode) ==========
@description('Hub network: create (new hub with optional Bastion and jumpbox), existing (reuse an Azure Landing Zone hub) or none')
@allowed(['create', 'existing', 'none'])
param hubMode string = 'create'

@description('Address space of the created hub virtual network')
param hubVnetAddressPrefix string = '10.10.0.0/22'

@description('AzureBastionSubnet prefix of the created hub')
param hubBastionSubnetPrefix string = '10.10.0.0/26'

@description('Jumpbox subnet prefix of the created hub')
param hubJumpboxSubnetPrefix string = '10.10.1.0/24'

@description('Deploy Azure Bastion in the created hub')
param deployBastion bool = true

@description('Deploy a Windows jumpbox in the created hub')
param deployJumpbox bool = true

@description('Jumpbox virtual machine size')
param jumpboxVmSize string = 'Standard_D2s_v4'

@description('Jumpbox local administrator user name')
param jumpboxAdminUsername string = 'contentflowadmin'

@description('Jumpbox local administrator password (the preprovision hook generates JUMPBOX_ADMIN_PASSWORD)')
@secure()
param jumpboxAdminPassword string = ''

@description('Existing hub virtual network resource ID (hubMode = existing)')
param existingHubVnetResourceId string = ''

@description('Configure the existing hub side: hub-to-workload peering and private DNS links to the hub virtual network (needs network permissions on the hub)')
param configureHubSide bool = true

@description('Use the existing hub\'s VPN/ExpressRoute gateway from the workload virtual network')
param useHubGateway bool = false

@description('Resource group ID that holds existing privatelink.* DNS zones (for example the landing zone connectivity resource group). Empty creates the zones in this resource group.')
param existingPrivateDnsZonesResourceGroupId string = ''

@description('Link the workload virtual network to the existing private DNS zones (disable when a hub DNS resolver answers for the zones)')
param linkVnetToExistingPrivateDnsZones bool = true

@description('Private IP of the hub firewall: routes all Container Apps egress through it. Empty uses the platform-managed egress.')
param hubFirewallPrivateIp string = ''

@description('Container Registry public network access. Empty (default): Enabled, so azd remote builds (ACR quick tasks) can push; registry access stays Entra-only and private-mode apps pull through the private endpoint. Disabled: fully private registry; push images from inside the network.')
@allowed(['', 'Enabled', 'Disabled'])
param containerRegistryPublicNetworkAccess string = ''

// ========== OBSERVABILITY REUSE PARAMETERS ==========
@description('Resource ID of an existing Log Analytics workspace (optional, a new one is created if not provided)')
param existingLogAnalyticsWorkspaceId string = ''

@description('Resource ID of an existing Application Insights component (optional, a new one is created if not provided)')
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

@description('Zone redundancy for the Container Apps environment (creates a virtual network in basic mode), Cosmos DB, Storage and the Container Registry. Set it before the first deployment: these settings cannot be changed in place.')
param enableZoneRedundancy bool = false

@description('Cosmos DB zone redundancy override: empty follows enableZoneRedundancy; false where zone-redundant Cosmos DB capacity is not available in the region (request access at https://aka.ms/cosmosdbquota)')
@allowed(['', 'true', 'false'])
param cosmosZoneRedundant string = ''

@description('Minimum replicas of the API and web apps (and worker) when zone redundancy is enabled (one per zone)')
@minValue(2)
param zoneRedundantMinReplicas int = 3

@description('Requests per minute allowed per authenticated caller on the API (0 disables the limit)')
@minValue(0)
param rateLimitPerMinute int = 300

@description('Maximum size in bytes of each file uploaded through the API')
@minValue(1)
param uploadMaxFileBytes int = 104857600

@description('Maximum number of files per upload request')
@minValue(1)
param uploadMaxFiles int = 20

@description('Maximum worker replicas; the worker scales out with the length of the vault task queue')
@minValue(1)
param workerMaxReplicas int = 5

@description('Queued vault tasks per worker replica before the worker scales out')
@minValue(1)
param workerQueueLengthPerReplica int = 20

@description('Enable Container Apps built-in authentication (EasyAuth): Entra ID token validation for the API and sign-in for the web app')
param enableContainerAppsAuth bool = true

@description('Days to retain execution records and result artifacts (0 keeps them indefinitely)')
@minValue(0)
param executionRetentionDays int = 90

@description('Email address that receives operational alerts (optional)')
param alertEmail string = ''

@description('Enable Key Vault purge protection')
param keyVaultEnablePurgeProtection bool = true

// ========== DEPLOYMENT MODE ==========
var isPrivate = deploymentMode == 'private'
// Zone-redundant Container Apps environments need a virtual network in both modes
var needsVnet = isPrivate || enableZoneRedundancy
var useExistingVnet = needsVnet && !empty(existingVnetResourceId)
var createHub = isPrivate && hubMode == 'create'
var useExistingHub = isPrivate && hubMode == 'existing'
var configureHub = createHub || (useExistingHub && configureHubSide)
var publicNetworkAccess = isPrivate ? 'Disabled' : 'Enabled'

// ========== VARIABLES ==========
var tags = {
  'azd-env-name': environmentName
  application: 'contentflow'
  deploymentMode: deploymentMode
}

var resourceToken = uniqueString(resourceGroup().id, environmentName, location)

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
var vnetName = 'vnet-${resourceToken}'
var hubVnetName = 'vnet-hub-${resourceToken}'
var jumpboxVmName = 'vm-jump-${take(resourceToken, 6)}'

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


// ========== NETWORK ==========
// Workload virtual network: created, or an existing one (optionally adding the ContentFlow subnets)
var workloadVnetResourceId = useExistingVnet
  ? existingVnetResourceId
  : '${resourceGroup().id}/providers/Microsoft.Network/virtualNetworks/${vnetName}'
var workloadVnetParts = split(workloadVnetResourceId, '/')
var vnetDnsServerList = map(filter(split(vnetDnsServers, ','), server => !empty(trim(server))), server => trim(server))

module workloadVnet 'modules/network/workload-vnet.bicep' = if (needsVnet && !useExistingVnet) {
  name: 'vnet-${resourceToken}'
  params: {
    vnetName: vnetName
    location: location
    addressPrefix: vnetAddressPrefix
    containerAppsSubnetName: containerAppsSubnetName
    containerAppsSubnetPrefix: containerAppsSubnetPrefix
    createPrivateEndpointSubnet: isPrivate
    privateEndpointSubnetName: privateEndpointSubnetName
    privateEndpointSubnetPrefix: privateEndpointSubnetPrefix
    dnsServers: vnetDnsServerList
    egressNextHopIp: isPrivate ? hubFirewallPrivateIp : ''
    tags: tags
  }
}

module existingVnetSubnets 'modules/network/existing-vnet-subnets.bicep' = if (useExistingVnet && createSubnetsInExistingVnet) {
  name: 'vnet-subnets-${resourceToken}'
  scope: resourceGroup(workloadVnetParts[2], workloadVnetParts[4])
  params: {
    vnetName: workloadVnetParts[8]
    location: location
    containerAppsSubnetName: containerAppsSubnetName
    containerAppsSubnetPrefix: containerAppsSubnetPrefix
    privateEndpointSubnetName: privateEndpointSubnetName
    privateEndpointSubnetPrefix: privateEndpointSubnetPrefix
    egressNextHopIp: isPrivate ? hubFirewallPrivateIp : ''
    tags: tags
  }
}

var containerAppsSubnetId = !needsVnet
  ? ''
  : (useExistingVnet
      ? (createSubnetsInExistingVnet
          ? existingVnetSubnets!.outputs.containerAppsSubnetId
          : '${existingVnetResourceId}/subnets/${containerAppsSubnetName}')
      : workloadVnet!.outputs.containerAppsSubnetId)
var privateEndpointSubnetId = !isPrivate
  ? ''
  : (useExistingVnet
      ? (createSubnetsInExistingVnet
          ? existingVnetSubnets!.outputs.privateEndpointSubnetId
          : '${existingVnetResourceId}/subnets/${privateEndpointSubnetName}')
      : workloadVnet!.outputs.privateEndpointSubnetId)

// Hub: created (with optional Bastion and Windows jumpbox) or an existing Azure Landing Zone hub
module hubNetwork 'modules/network/hub-network.bicep' = if (createHub) {
  name: 'hub-${resourceToken}'
  params: {
    hubVnetName: hubVnetName
    location: location
    addressPrefix: hubVnetAddressPrefix
    deployBastion: deployBastion
    bastionSubnetPrefix: hubBastionSubnetPrefix
    deployJumpbox: deployJumpbox
    jumpboxSubnetPrefix: hubJumpboxSubnetPrefix
    jumpboxVmName: jumpboxVmName
    jumpboxVmSize: jumpboxVmSize
    jumpboxAdminUsername: jumpboxAdminUsername
    jumpboxAdminPassword: deployJumpbox && empty(jumpboxAdminPassword)
      ? fail('jumpboxAdminPassword is required to deploy the jumpbox (azd: the preprovision hook sets JUMPBOX_ADMIN_PASSWORD)')
      : jumpboxAdminPassword
    namePrefix: resourceToken
    tags: tags
  }
}

var hubVnetResourceId = useExistingHub
  ? (empty(existingHubVnetResourceId) ? fail('existingHubVnetResourceId is required when hubMode is existing') : existingHubVnetResourceId)
  : '${resourceGroup().id}/providers/Microsoft.Network/virtualNetworks/${hubVnetName}'
var hubVnetParts = split(hubVnetResourceId, '/')

// Hub side first: a workload peering that uses the hub gateway needs the hub to allow gateway transit
module hubToWorkloadPeering 'modules/network/vnet-peering.bicep' = if (configureHub) {
  name: 'peer-hub-workload-${resourceToken}'
  scope: resourceGroup(hubVnetParts[2], hubVnetParts[4])
  params: {
    localVnetName: hubVnetParts[8]
    remoteVnetId: workloadVnetResourceId
    peeringName: 'peer-${workloadVnetParts[8]}'
    allowGatewayTransit: useExistingHub && useHubGateway
  }
  dependsOn: [
    hubNetwork
    workloadVnet
    existingVnetSubnets
  ]
}

module workloadToHubPeering 'modules/network/vnet-peering.bicep' = if (isPrivate && hubMode != 'none') {
  name: 'peer-workload-hub-${resourceToken}'
  scope: resourceGroup(workloadVnetParts[2], workloadVnetParts[4])
  params: {
    localVnetName: workloadVnetParts[8]
    remoteVnetId: hubVnetResourceId
    peeringName: 'peer-${hubVnetParts[8]}'
    useRemoteGateways: useExistingHub && useHubGateway
  }
  dependsOn: [
    hubNetwork
    workloadVnet
    existingVnetSubnets
    hubToWorkloadPeering
  ]
}

// Private DNS: zones created here and linked to the workload and hub networks, or existing (landing zone) zones reused
var privateDnsZoneNames = {
  blob: 'privatelink.blob.${environment().suffixes.storage}'
  queue: 'privatelink.queue.${environment().suffixes.storage}'
  cosmos: 'privatelink.documents.azure.com'
  appConfig: 'privatelink.azconfig.io'
  keyVault: 'privatelink.vaultcore.azure.net'
  containerRegistry: 'privatelink.azurecr.io'
  cognitiveServices: 'privatelink.cognitiveservices.azure.com'
  openAi: 'privatelink.openai.azure.com'
  aiServices: 'privatelink.services.ai.azure.com'
}
var reusePrivateDnsZones = isPrivate && !empty(existingPrivateDnsZonesResourceGroupId)
var privateDnsZonesResourceGroupId = reusePrivateDnsZones ? existingPrivateDnsZonesResourceGroupId : resourceGroup().id
var privateDnsZonesRgParts = split(privateDnsZonesResourceGroupId, '/')
var privateDnsZoneIds = toObject(
  items(privateDnsZoneNames),
  zone => zone.key,
  zone => '${privateDnsZonesResourceGroupId}/providers/Microsoft.Network/privateDnsZones/${zone.value}'
)
var privateDnsLinkVnetIds = concat([workloadVnetResourceId], configureHub ? [hubVnetResourceId] : [])

module privateDnsZones 'modules/network/private-dns-zones.bicep' = if (isPrivate && !reusePrivateDnsZones) {
  name: 'private-dns-${resourceToken}'
  params: {
    zoneNames: map(items(privateDnsZoneNames), zone => zone.value)
    createZones: true
    vnetIds: privateDnsLinkVnetIds
    tags: tags
  }
  dependsOn: [
    workloadVnet
    existingVnetSubnets
    hubNetwork
  ]
}

module existingPrivateDnsZoneLinks 'modules/network/private-dns-zones.bicep' = if (reusePrivateDnsZones && linkVnetToExistingPrivateDnsZones) {
  name: 'private-dns-links-${resourceToken}'
  scope: resourceGroup(privateDnsZonesRgParts[2], privateDnsZonesRgParts[4])
  params: {
    zoneNames: map(items(privateDnsZoneNames), zone => zone.value)
    createZones: false
    vnetIds: [workloadVnetResourceId]
    tags: tags
  }
  dependsOn: [
    workloadVnet
    existingVnetSubnets
  ]
}

// ========== STORAGE ACCOUNT  ==========

module storage 'modules/storage.bicep' = {
  name: 'storage-${resourceToken}'
  params: {
    storageAccountName: storageAccountName
    location: location
    docsContainerName: docsContainerName
    roleAssignedManagedIdentityPrincipalIds: [userAssignedIdentity.outputs.principalId]
    publicNetworkAccess: publicNetworkAccess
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

// ========== COSMOS DB ==========

module cosmos 'modules/cosmos.bicep' = {
  name: 'cosmos-${resourceToken}'
  params: {
    location: location
    cosmosAccountName: cosmosAccountName
    cosmosDbName: cosmosDbName
    // pipeline_executions and vault_executions expire after the retention period; vault_exec_locks enables per-item
    // TTL (defaultTtl -1) so stale locks expire by their own ttl field
    cosmosDBContainerNames: [for container in cosmosDBContainerNames: union(container,
      contains(['pipeline_executions', 'vault_executions'], container.name) && executionRetentionDays > 0 ? { defaultTtl: executionRetentionDays * 86400 } : {},
      container.name == 'vault_exec_locks' ? { defaultTtl: -1 } : {})]
    cosmosDBDataContributorPrincipalIds: !empty(principalId) ? [userAssignedIdentity.outputs.principalId, principalId] : [userAssignedIdentity.outputs.principalId]
    zoneRedundant: empty(cosmosZoneRedundant) ? enableZoneRedundancy : cosmosZoneRedundant == 'true'
    publicNetworkAccess: publicNetworkAccess
    tags: tags
  }
}

// ========== APP CONFIGURATION ==========

module appConfigStore 'modules/app-config-store.bicep' = {
  name: 'appConfig-${resourceToken}'
  params: {
    appConfigStoreName: appConfigStoreName
    location: location
    roleAssignedManagedIdentityPrincipalIds: [userAssignedIdentity.outputs.principalId]
    publicNetworkAccess: publicNetworkAccess
    tags: tags
  }
}

// ========== WORKLOAD SETTINGS ==========
// Passed to the containers as environment variables in both modes. Basic mode also writes them to App Configuration
// (contentflow.<common|api|worker>.<NAME>), which takes precedence over the environment, so operators can change
// them without a new revision. In private mode ARM cannot write App Configuration data from outside the network
// (that requires an Azure Resource Manager private link); manage overrides from inside the network instead.
var commonSettings = {
  COSMOS_DB_ENDPOINT: cosmos.outputs.cosmosEndpoint
  COSMOS_DB_NAME: cosmosDbName
  BLOB_STORAGE_ACCOUNT_NAME: storageAccountName
  BLOB_STORAGE_CONTAINER_NAME: docsContainerName
  STORAGE_ACCOUNT_WORKER_QUEUE_URL: storage.outputs.primaryQueueEndpoint
  STORAGE_WORKER_QUEUE_NAME: workerQueueName
}

var apiSettings = {
  API_ENABLED: 'True'
  LOG_LEVEL: 'INFO'
  API_SERVER_HOST: '0.0.0.0'
  API_SERVER_PORT: '${apiContainerAppTargetPort}'
  API_SERVER_WORKERS: '1'
  // Internal ingress FQDN of the worker
  WORKER_ENGINE_API_ENDPOINT: isFullProfile ? 'https://${workerContainerAppName}.internal.${containerAppsEnvironment.outputs.defaultDomain}' : ''
}

var workerSettings = {
  NUM_PROCESSING_WORKERS: '4'
  NUM_SOURCE_WORKERS: '2'
  LOG_LEVEL: 'INFO'
  DEBUG: 'false'
  API_ENABLED: '${workerAPIEnabled}'
  API_HOST: '0.0.0.0'
  API_PORT: '${workerContainerAppTargetPort}'
  QUEUE_POLL_INTERVAL_SECONDS: '5'
  QUEUE_VISIBILITY_TIMEOUT_SECONDS: '300'
  QUEUE_MAX_MESSAGES: '1'
  MAX_TASK_RETRIES: '3'
  TASK_TIMEOUT_SECONDS: '600'
  DEFAULT_POLLING_INTERVAL_SECONDS: '60'
  SCHEDULER_SLEEP_INTERVAL_SECONDS: '5'
  LOCK_TTL_SECONDS: '300'
  // Crawl checkpoints overlap the previous crawl so blobs committed while a crawl starts aren't missed
  CHECKPOINT_OVERLAP_SECONDS: '5'
  // In-flight work may finish on scale-in before being released; keep below terminationGracePeriodSeconds (120)
  SHUTDOWN_GRACE_SECONDS: '90'
}

// Governance settings are environment-only (never read from App Configuration)
var workerGovernanceEnvironmentVariables = [
  { name: 'PIPELINE_APPROVAL_REQUIRED', value: string(pipelineApprovalRequired) }
]

var apiSettingsEnvironmentVariables = map(items(union(commonSettings, apiSettings)), s => { name: s.key, value: s.value })
var workerSettingsEnvironmentVariables = map(items(union(commonSettings, workerSettings)), s => { name: s.key, value: s.value })

module appConfigStoreKeys 'modules/app-config-store-keys.bicep' = if (!isPrivate) {
  name: 'appConfigKeys-${resourceToken}'
  params: {
    appConfigStoreName: appConfigStore.outputs.name
    configurationKeyValues: concat(
      map(items(commonSettings), s => { name: 'contentflow.common.${s.key}', value: s.value, contentType: 'text/plain' }),
      map(items(apiSettings), s => { name: 'contentflow.api.${s.key}', value: s.value, contentType: 'text/plain' }),
      map(items(workerSettings), s => { name: 'contentflow.worker.${s.key}', value: s.value, contentType: 'text/plain' }),
      [{ name: 'sentinel', value: '1', contentType: 'text/plain' }]
    )
  }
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
    // Private endpoints need Premium
    sku: isPrivate ? 'Premium' : 'Standard'
    // azd remote builds run as ACR quick tasks, which authenticate with a run token that the tasks network bypass
    // (system-assigned identity tokens only) does not cover, so they push over the public endpoint
    publicNetworkAccess: containerRegistryPublicNetworkAccess == 'Disabled' ? 'Disabled' : 'Enabled'
    allowTasksNetworkBypass: isPrivate
    tags: tags
  }
}

// ========== CONTAINER APPS ENVIRONMENT ==========
// Private mode: internal environment in the workload VNet. Basic mode: external; VNet-integrated only for zone redundancy.

module containerAppsEnvironment 'modules/container-apps-environment.bicep' = {
  name: 'cae-la-${resourceToken}'
  params: {
    containerAppsEnvironmentName: containerAppsEnvironmentName
    // Diagnostic settings send the environment's logs to the workspace (created or existing)
    logAnalyticsWorkspaceResourceId: logAnalyticsWorkspaceResourceId
    userAssignedResourceIds: [userAssignedIdentity.outputs.resourceId]
    location: location
    infrastructureSubnetId: containerAppsSubnetId
    internal: isPrivate
    zoneRedundant: enableZoneRedundancy
    tags: tags
  }
  dependsOn: [
    logAnalytics
    // Egress through a hub firewall must be routable while the environment is created
    workloadToHubPeering
    hubToWorkloadPeering
  ]
}

// Internal environments: <default domain> and *.<default domain> resolve to the environment's internal IP
module containerAppsPrivateDns 'modules/network/container-apps-private-dns.bicep' = if (isPrivate) {
  name: 'cae-dns-${resourceToken}'
  params: {
    defaultDomain: containerAppsEnvironment.outputs.defaultDomain
    staticIp: containerAppsEnvironment.outputs.staticIp
    vnetIds: privateDnsLinkVnetIds
    tags: tags
  }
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
    privateEndpointSubnetId: privateEndpointSubnetId
    privateDnsZoneIds: isPrivate ? {
      cognitiveServices: privateDnsZoneIds.cognitiveServices
      openAi: privateDnsZoneIds.openAi
      aiServices: privateDnsZoneIds.aiServices
    } : {}
    tags: tags
  }
  dependsOn: [
    privateDnsZones
    existingPrivateDnsZoneLinks
  ]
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
    publicNetworkAccess: publicNetworkAccess
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    tags: tags
  }
}

// ========== PRIVATE ENDPOINTS (private mode) ==========
// AI Foundry's private endpoint is created by its module
var privateEndpointDefinitions = isPrivate ? [
  {
    name: 'pe-${storageAccountName}-blob'
    resourceId: resourceId('Microsoft.Storage/storageAccounts', storageAccountName)
    groupId: 'blob'
    zone: 'blob'
  }
  {
    name: 'pe-${storageAccountName}-queue'
    resourceId: resourceId('Microsoft.Storage/storageAccounts', storageAccountName)
    groupId: 'queue'
    zone: 'queue'
  }
  {
    name: 'pe-${cosmosAccountName}'
    resourceId: resourceId('Microsoft.DocumentDB/databaseAccounts', cosmosAccountName)
    groupId: 'Sql'
    zone: 'cosmos'
  }
  {
    name: 'pe-${appConfigStoreName}'
    resourceId: resourceId('Microsoft.AppConfiguration/configurationStores', appConfigStoreName)
    groupId: 'configurationStores'
    zone: 'appConfig'
  }
  {
    name: 'pe-${keyVaultName}'
    resourceId: resourceId('Microsoft.KeyVault/vaults', keyVaultName)
    groupId: 'vault'
    zone: 'keyVault'
  }
  {
    name: 'pe-${containerRegistryName}'
    resourceId: resourceId('Microsoft.ContainerRegistry/registries', containerRegistryName)
    groupId: 'registry'
    zone: 'containerRegistry'
  }
] : []

@batchSize(1)
module privateEndpoints 'modules/private-endpoint.bicep' = [
  for endpoint in privateEndpointDefinitions: {
    name: '${endpoint.name}-${resourceToken}'
    params: {
      name: endpoint.name
      location: location
      subnetId: privateEndpointSubnetId
      privateLinkServiceId: endpoint.resourceId
      groupId: endpoint.groupId
      privateDnsZoneIds: [privateDnsZoneIds[endpoint.zone]]
      tags: tags
    }
    dependsOn: [
      storage
      cosmos
      appConfigStore
      keyVault
      containerRegistry
      privateDnsZones
      existingPrivateDnsZoneLinks
    ]
  }
]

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

// ========== CONTAINER APPS AUTHENTICATION (EasyAuth) ==========
// API: the platform rejects requests without a valid Entra token for the API (the app still validates tokens and roles).
// Web: users sign in before the single-page app is served (ID token flow; no client secret).
var entraOpenIdIssuer = '${environment().authentication.loginEndpoint}${entraTenantId}/v2.0'
var apiAllowedApplications = filter(split(apiAllowedClientAppIds, ','), id => !empty(id))
var apiAuthConfig = enableContainerAppsAuth ? {
  platform: {
    enabled: true
  }
  globalValidation: {
    unauthenticatedClientAction: 'Return401'
    excludedPaths: ['/', '/healthz', '/readyz']
  }
  httpSettings: {
    requireHttps: true
  }
  login: {
    tokenStore: {
      enabled: false
    }
  }
  identityProviders: {
    azureActiveDirectory: {
      enabled: true
      registration: {
        clientId: entraApiClientId
        openIdIssuer: entraOpenIdIssuer
      }
      validation: {
        allowedAudiences: ['api://${entraApiClientId}', entraApiClientId]
        defaultAuthorizationPolicy: empty(apiAllowedApplications) ? null : {
          allowedApplications: apiAllowedApplications
        }
      }
    }
  }
} : {}
var webAuthConfig = enableContainerAppsAuth && !empty(entraWebClientId) ? {
  platform: {
    enabled: true
  }
  globalValidation: {
    unauthenticatedClientAction: 'RedirectToLoginPage'
    redirectToProvider: 'azureactivedirectory'
  }
  httpSettings: {
    requireHttps: true
  }
  login: {
    tokenStore: {
      enabled: false
    }
    preserveUrlFragmentsForLogins: true
  }
  identityProviders: {
    azureActiveDirectory: {
      enabled: true
      registration: {
        clientId: entraWebClientId
        openIdIssuer: entraOpenIdIssuer
      }
      validation: {
        allowedAudiences: [entraWebClientId]
      }
    }
  }
} : {}

// Zone-redundant deployments keep at least one replica per availability zone
var minReplicas = enableZoneRedundancy ? zoneRedundantMinReplicas : 1

var apiSecurityEnvironmentVariables = [
  { name: 'ENVIRONMENT', value: 'production' }
  { name: 'AUTH_ENABLED', value: 'true' }
  { name: 'AUTH_TENANT_ID', value: entraTenantId }
  { name: 'AUTH_API_CLIENT_ID', value: entraApiClientId }
  { name: 'AUTH_ALLOWED_CLIENT_APP_IDS', value: apiAllowedClientAppIds }
  { name: 'PIPELINE_APPROVAL_REQUIRED', value: string(pipelineApprovalRequired) }
  { name: 'PIPELINE_ALLOW_SELF_APPROVAL', value: string(pipelineAllowSelfApproval) }
  { name: 'FEATURE_VAULTS_ENABLED', value: string(isFullProfile) }
  { name: 'FEATURE_PIPELINE_AUTHORING_ENABLED', value: string(pipelineAuthoringEnabled) }
  { name: 'EXECUTION_RESULT_PREFIX', value: executionArtifactsPrefix }
  { name: 'EXECUTION_DRAIN_SECONDS', value: '240' }
  // Security-relevant settings are read from the environment only; the API ignores them in App Configuration
  { name: 'DEBUG', value: 'false' }
  { name: 'CORS_ALLOW_CREDENTIALS', value: 'false' }
  { name: 'CORS_ALLOW_ORIGINS', value: join(apiCorsAllowedOrigins, ',') }
  { name: 'RATE_LIMIT_PER_MINUTE', value: string(rateLimitPerMinute) }
  { name: 'UPLOAD_MAX_FILE_BYTES', value: string(uploadMaxFileBytes) }
  { name: 'UPLOAD_MAX_FILES', value: string(uploadMaxFiles) }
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
    // Browser clients call the API directly; in private mode the environment itself is internal
    externalIngress: true
    corsAllowedOrigins: apiCorsAllowedOrigins
    authConfig: apiAuthConfig
    livenessProbePath: '/healthz'
    readinessProbePath: '/readyz'
    startupProbePath: '/healthz'
    // Graceful drain of in-flight executions on scale-in and revision changes (EXECUTION_DRAIN_SECONDS)
    terminationGracePeriodSeconds: 300
    cpuCores: 2
    memoryInGB: '4Gi'
    minReplicas: minReplicas
    maxReplicas: max(minReplicas, 2)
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
    ], aiModelEnvironmentVariables, apiSecurityEnvironmentVariables, apiSettingsEnvironmentVariables)
    tags: union(tags, { 'azd-service-name': 'api' })
  }
  dependsOn: [
    // Private mode: the registry and dependencies are only reachable through their private endpoints
    privateEndpoints
    containerAppsPrivateDns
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
    minReplicas: minReplicas
    maxReplicas: max(minReplicas, workerMaxReplicas)
    // Scale processing capacity with the backlog of vault tasks (KEDA azure-queue scaler, managed identity)
    scaleRules: [
      {
        name: 'vault-task-queue'
        azureQueue: {
          accountName: storageAccountName
          queueName: workerQueueName
          queueLength: workerQueueLengthPerReplica
          identity: userAssignedIdentity.outputs.resourceId
        }
      }
    ]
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
    ], aiModelEnvironmentVariables, workerSettingsEnvironmentVariables, workerGovernanceEnvironmentVariables)
    tags: union(tags, { 'azd-service-name': 'worker' })
  }
  dependsOn: [
    // Private mode: the registry and dependencies are only reachable through their private endpoints
    privateEndpoints
    containerAppsPrivateDns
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
    minReplicas: minReplicas
    maxReplicas: minReplicas
    authConfig: webAuthConfig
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
    // Private mode: the registry and dependencies are only reachable through their private endpoints
    privateEndpoints
    containerAppsPrivateDns
  ]
}

// ========== OUTPUTS ==========
// azd removes output values from the environment on `azd down`, so no output may share a name with an azd input variable
// (for example DEPLOYMENT_MODE or AZURE_LOCATION): the next `azd up` would lose the setting.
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
output ZONE_REDUNDANCY_ENABLED bool = enableZoneRedundancy
// True while an app runs the placeholder image; the postdeploy hook then re-provisions to apply replicas and probes
output APPS_USE_PLACEHOLDER_IMAGE bool = empty(apiImageName) || (isFullProfile && (empty(workerImageName) || empty(webImageName)))
output CONTAINER_APPS_AUTH_ENABLED bool = enableContainerAppsAuth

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
output AI_PROJECT_NAME string = aiFoundry.outputs.aiProjectName
output AI_SERVICES_NAME string = aiFoundry.outputs.aiServicesName
output AZURE_OPENAI_ENDPOINT string = aiFoundry.outputs.openAIEndpoint
output AZURE_OPENAI_DEPLOYMENT_NAME string = aiFoundry.outputs.chatModelDeploymentName
output AZURE_CONTENT_UNDERSTANDING_ENDPOINT string = aiFoundry.outputs.contentUnderstandingEndpoint
output AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT string = aiFoundry.outputs.cuCompletionDeploymentName
output AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT string = aiFoundry.outputs.cuEmbeddingDeploymentName

// Network outputs
output VNET_RESOURCE_ID string = needsVnet ? workloadVnetResourceId : ''
output CONTAINER_APPS_SUBNET_ID string = containerAppsSubnetId
output PRIVATE_ENDPOINT_SUBNET_ID string = privateEndpointSubnetId
output HUB_VNET_RESOURCE_ID string = isPrivate && hubMode != 'none' ? hubVnetResourceId : ''
output BASTION_NAME string = createHub ? hubNetwork!.outputs.bastionName : ''
output JUMPBOX_VM_NAME string = createHub ? hubNetwork!.outputs.jumpboxVmName : ''
output PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID string = isPrivate ? privateDnsZonesResourceGroupId : ''

// Container Apps Environment outputs (for example to publish the internal environment through an Application Gateway):
// - CAE_STATIC_IP: environment IP (internal load balancer IP in private mode)
// - CAE_DEFAULT_DOMAIN: domain suffix of the apps (a private DNS zone of this name is created in private mode)
output CAE_STATIC_IP string = containerAppsEnvironment.outputs.staticIp
output CAE_DEFAULT_DOMAIN string = containerAppsEnvironment.outputs.defaultDomain
// - RESOURCE_TOKEN: unique suffix used in all resource names
output RESOURCE_TOKEN string = resourceToken
