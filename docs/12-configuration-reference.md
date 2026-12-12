# Configuration reference

This is the complete reference for configuring ContentFlow: the azd environment variables that drive deployment,
the API and worker runtime settings, the web app's runtime configuration, the environment variables read by the
library and executors, and the Azure App Configuration key layout and precedence rules that connect them. Values
were checked against [`infra/bicep/main.parameters.json`](../infra/bicep/main.parameters.json),
[`infra/bicep/main.bicep`](../infra/bicep/main.bicep), [`contentflow-api/app/settings.py`](../contentflow-api/app/settings.py),
[`contentflow-worker/app/settings.py`](../contentflow-worker/app/settings.py), [`contentflow-web/src/lib/runtimeConfig.ts`](../contentflow-web/src/lib/runtimeConfig.ts)
and [`contentflow-lib/contentflow/utils/`](../contentflow-lib/contentflow/utils/).

## Contents

- [How configuration flows](#how-configuration-flows)
- [App Configuration keys and precedence](#app-configuration-keys-and-precedence)
- [azd environment variables (deployment)](#azd-environment-variables-deployment)
- [API settings](#api-settings)
- [Worker settings](#worker-settings)
- [Web runtime configuration](#web-runtime-configuration)
- [Library and executor environment variables](#library-and-executor-environment-variables)
- [Related documents](#related-documents)

## How configuration flows

```mermaid
flowchart LR
    azd["azd environment<br/>(azd env set NAME value)"] --> params["main.parameters.json<br/>${NAME=default}"]
    params --> bicep["main.bicep parameters"]
    bicep --> env["Container environment variables<br/>(API, worker, web) - both modes"]
    bicep --> appcs["App Configuration keys<br/>contentflow.common|api|worker.NAME<br/>(basic mode only)"]
    appcs --> api["API / worker settings"]
    env --> api
    env --> lib["Executors (contentflow-lib)<br/>read os.environ"]
    env --> webcfg["web /config.js + nginx CSP"]
```

1. **Deployment time.** azd variables are substituted into `main.parameters.json` and become Bicep parameters.
   Change one with `azd env set <NAME> <value>` followed by `azd provision`, or `azd up`.
2. **Container environment.** Bicep builds three groups of workload settings: `commonSettings`, `apiSettings`
   and `workerSettings`. It passes them to the API and worker container apps as **environment variables in both
   deployment modes**. The API also receives security settings (`apiSecurityEnvironmentVariables`), and both apps
   receive the AI model settings (`aiModelEnvironmentVariables`), as environment variables only.
3. **App Configuration (basic mode only).** The same workload settings are also written to Azure App Configuration as
   `contentflow.common.<NAME>`, `contentflow.api.<NAME>` and `contentflow.worker.<NAME>`, plus a `sentinel` key.
   In **private** mode, Azure Resource Manager can't write App Configuration data from outside the network, so no keys
   are written and the containers use their environment variables. You can still add overrides from inside the network.
4. **Runtime.** The API and worker read App Configuration first, then the environment, then code defaults. Executors
   in [`contentflow-lib`](../contentflow-lib/) read only the process environment.

## App Configuration keys and precedence

### Precedence

| Component | Resolution order | Scope |
|---|---|---|
| API | 1. App Configuration (`contentflow.common.*`, then `contentflow.api.*`, with the prefix stripped) → 2. environment variable (including a local `.env` file) → 3. `AppSettings` default | Every `AppSettings` field except the [environment-only settings](#environment-only-api-settings). Empty values are ignored. |
| Worker | 1. App Configuration (`contentflow.common.*` plus `APP_CONFIG_KEY_FILTERS`, default `contentflow.worker.*`) → 2. environment variable (including `.env`) → 3. `WorkerSettings` default | Only the [overridable worker keys](#worker-settings). Other worker settings come from the environment only. |
| Executors (library) | Environment variable → executor default | `${ENV_VAR}` setting references and the `AZURE_*` variables in [Library and executor environment variables](#library-and-executor-environment-variables) |
| Web | `/config.js` (generated from container environment variables) → `VITE_*` build-time variables → default | See [Web runtime configuration](#web-runtime-configuration) |

App Configuration is used only when `AZURE_APP_CONFIG_ENDPOINT` is set. The identity needs **App Configuration Data
Reader**. App Configuration Key Vault references are resolved with the same identity.

### Environment-only API settings

Settings that change the API's security posture are read **only** from the container environment. If App
Configuration holds one of them, the API ignores it and logs a warning each time it loads settings:

- `ENVIRONMENT`, `DEBUG`, `API_DOCS_ENABLED`, `MAX_REQUEST_BODY_BYTES`
- every setting that starts with `AUTH_`, `CORS_`, `PIPELINE_`, `FEATURE_`, `EXECUTION_`, `RATE_LIMIT_` or `UPLOAD_`

Changing them therefore needs a change to the container app (azd variable and `azd provision`, or a new revision),
which is governed by Azure RBAC on the container app rather than by write access to App Configuration. Operational
settings (log level, data store names, server settings) can still be overridden in App Configuration.

> [!NOTE]
> Deployments provisioned before this change have `contentflow.api.DEBUG`, `contentflow.api.CORS_ALLOW_ORIGINS` and
> `contentflow.api.CORS_ALLOW_CREDENTIALS` keys in App Configuration. `azd provision` doesn't delete them; they're
> ignored, and you can delete them to silence the warning.

### Key layout (basic mode)

All keys have no label and content type `text/plain`. These keys are written at deployment:

| Key | Value deployed |
|---|---|
| `contentflow.common.COSMOS_DB_ENDPOINT` | Cosmos DB account endpoint |
| `contentflow.common.COSMOS_DB_NAME` | `contentflow` |
| `contentflow.common.BLOB_STORAGE_ACCOUNT_NAME` | Storage account name (`st<token>`) |
| `contentflow.common.BLOB_STORAGE_CONTAINER_NAME` | `content` |
| `contentflow.common.STORAGE_ACCOUNT_WORKER_QUEUE_URL` | `https://<storage-account>.queue.core.windows.net/` |
| `contentflow.common.STORAGE_WORKER_QUEUE_NAME` | `contentflow-execution-requests` |
| `contentflow.api.API_ENABLED` | `True` (not used by the API) |
| `contentflow.api.LOG_LEVEL` | `INFO` |
| `contentflow.api.API_SERVER_HOST` | `0.0.0.0` |
| `contentflow.api.API_SERVER_PORT` | `8090` |
| `contentflow.api.API_SERVER_WORKERS` | `1` |
| `contentflow.api.WORKER_ENGINE_API_ENDPOINT` | `https://<worker-app>.internal.<environment-domain>` (empty for `api-only`) |
| `contentflow.worker.NUM_PROCESSING_WORKERS` | `4` |
| `contentflow.worker.NUM_SOURCE_WORKERS` | `2` |
| `contentflow.worker.LOG_LEVEL` | `INFO` |
| `contentflow.worker.DEBUG` | `false` |
| `contentflow.worker.API_ENABLED` | `true` |
| `contentflow.worker.API_HOST` | `0.0.0.0` |
| `contentflow.worker.API_PORT` | `8099` |
| `contentflow.worker.QUEUE_POLL_INTERVAL_SECONDS` | `5` |
| `contentflow.worker.QUEUE_VISIBILITY_TIMEOUT_SECONDS` | `300` |
| `contentflow.worker.QUEUE_MAX_MESSAGES` | `1` |
| `contentflow.worker.MAX_TASK_RETRIES` | `3` |
| `contentflow.worker.TASK_TIMEOUT_SECONDS` | `600` |
| `contentflow.worker.DEFAULT_POLLING_INTERVAL_SECONDS` | `60` |
| `contentflow.worker.SCHEDULER_SLEEP_INTERVAL_SECONDS` | `5` |
| `contentflow.worker.LOCK_TTL_SECONDS` | `300` |
| `contentflow.worker.SHUTDOWN_GRACE_SECONDS` | `90` |
| `contentflow.worker.CHECKPOINT_OVERLAP_SECONDS` | `5` |
| `sentinel` | `1`. Change it to signal a configuration refresh. |

To override another operational API setting, add a key with the matching prefix, for example
`contentflow.api.LOG_LEVEL = DEBUG`. [Environment-only settings](#environment-only-api-settings) such as
`RATE_LIMIT_*` or `EXECUTION_*` are ignored in App Configuration; change them on the container app instead.

```bash
az appconfig kv set --endpoint "$(azd env get-value APP_CONFIG_ENDPOINT)" --auth-mode login \
  --key contentflow.api.LOG_LEVEL --value DEBUG --yes
az appconfig kv set --endpoint "$(azd env get-value APP_CONFIG_ENDPOINT)" --auth-mode login \
  --key sentinel --value "$(date +%s)" --yes
```

> [!NOTE]
> `azd provision` writes the deployed keys again, so a manual change to one of the keys above is overwritten on the
> next provision. Keys you add yourself are left alone. Change deployed values through azd variables or Bicep instead.

### When changes take effect

| Component | Behavior |
|---|---|
| API, environment-only settings | Change the container app's environment variables (azd variable and `azd provision`, or a new revision). The new revision restarts the API. |
| API, App Configuration overrides | The API reloads its settings at most every 10 minutes. On reload it asks the App Configuration provider to refresh, and the provider reloads keys when the `sentinel` key has changed (checked at most every 5 minutes). Most operational settings (`COSMOS_DB_*`, `BLOB_STORAGE_*`, `LOG_LEVEL`, `API_SERVER_*`) are read at startup, so restart the API after changing them. |
| Worker | Settings are loaded once per process start. Restart the worker. |
| Executors | Environment only. Change the container app's environment variables, which creates a new revision. |
| Web | `/config.js` is regenerated at container start |

## azd environment variables (deployment)

Set these with `azd env set <NAME> <value>` before `azd provision` or `azd up`. Bicep and Terraform read the same
variables: [`infra/bicep/main.parameters.json`](../infra/bicep/main.parameters.json) and
[`infra/terraform/main.tfvars.json`](../infra/terraform/main.tfvars.json) map each one to a template parameter with the
same default. The table below is generated from `main.parameters.json` (variable name and default) and `main.bicep`
(type, allowed values, description). **Modes**
shows where a variable has an effect: `both`, `private`, or `private; basic + zone redundancy` for the workload
network settings that basic mode uses only when zone redundancy is enabled. For when and why to change them, see the
[Deployment guide](03-deployment-guide.md).

<!-- Generated from infra/bicep/main.parameters.json and infra/bicep/main.bicep: 65 variables -->

### Deployment mode

| azd variable | Bicep parameter | Terraform variable | Type | Default | Modes | Description |
|---|---|---|---|---|---|---|
| `DEPLOYMENT_MODE` | `deploymentMode` | `deployment_mode` | string | `basic` | both | Deployment mode: basic (public endpoints) or private (private networking). Allowed: `basic`, `private`. |

### Environment (required)

| azd variable | Bicep parameter | Terraform variable | Type | Default | Modes | Description |
|---|---|---|---|---|---|---|
| `AZURE_ENV_NAME` | `environmentName` | `environment_name` | string | *(set by `azd init` / `azd env new`)* | both | Name of the environment that can be used as part of naming resource convention |
| `AZURE_LOCATION` | `location` | `location` | string | *(prompted by azd)* | both | Primary location for all resources, defaults to resource group location |
| `AZURE_AI_FOUNDRY_LOCATION` | `foundryLocation` | `foundry_location` | string | *(required: azd prompts, no default)* | both | Location for AI Foundry resources |
| `AZURE_PRINCIPAL_ID` | `principalId` | `principal_id` | string | *(set by azd: signed-in principal)* | both | ID of the user running the deployment |

### Workload network

| azd variable | Bicep parameter | Terraform variable | Type | Default | Modes | Description |
|---|---|---|---|---|---|---|
| `EXISTING_VNET_RESOURCE_ID` | `existingVnetResourceId` | `existing_vnet_resource_id` | string | *(empty)* | private; basic + zone redundancy | Existing workload virtual network resource ID. Empty creates a virtual network. |
| `CREATE_SUBNETS_IN_EXISTING_VNET` | `createSubnetsInExistingVnet` | `create_subnets_in_existing_vnet` | bool | `false` | private; basic + zone redundancy | Create the ContentFlow subnets in the existing virtual network (false: they must already exist) |
| `VNET_ADDRESS_PREFIX` | `vnetAddressPrefix` | `vnet_address_prefix` | string | `10.20.0.0/22` | private; basic + zone redundancy | Address space of the created workload virtual network |
| `CONTAINER_APPS_SUBNET_NAME` | `containerAppsSubnetName` | `container_apps_subnet_name` | string | `snet-container-apps` | private; basic + zone redundancy | Container Apps environment infrastructure subnet name |
| `CONTAINER_APPS_SUBNET_PREFIX` | `containerAppsSubnetPrefix` | `container_apps_subnet_prefix` | string | `10.20.0.0/23` | private; basic + zone redundancy | Container Apps subnet prefix (at least /27, delegated to Microsoft.App/environments) |
| `PRIVATE_ENDPOINT_SUBNET_NAME` | `privateEndpointSubnetName` | `private_endpoint_subnet_name` | string | `snet-private-endpoints` | private | Private endpoint subnet name (private mode) |
| `PRIVATE_ENDPOINT_SUBNET_PREFIX` | `privateEndpointSubnetPrefix` | `private_endpoint_subnet_prefix` | string | `10.20.2.0/24` | private | Private endpoint subnet prefix (private mode) |
| `VNET_DNS_SERVERS` | `vnetDnsServers` | `vnet_dns_servers` | string | *(empty)* | private; basic + zone redundancy | Custom DNS servers for the created workload virtual network, comma-separated (for example the hub DNS resolver). Empty uses Azure DNS. |

### Hub network (private mode)

| azd variable | Bicep parameter | Terraform variable | Type | Default | Modes | Description |
|---|---|---|---|---|---|---|
| `HUB_MODE` | `hubMode` | `hub_mode` | string | `create` | private | Hub network: create (new hub with optional Bastion and jumpbox), existing (reuse an Azure Landing Zone hub) or none. Allowed: `create`, `existing`, `none`. |
| `HUB_VNET_ADDRESS_PREFIX` | `hubVnetAddressPrefix` | `hub_vnet_address_prefix` | string | `10.10.0.0/22` | private | Address space of the created hub virtual network |
| `HUB_BASTION_SUBNET_PREFIX` | `hubBastionSubnetPrefix` | `hub_bastion_subnet_prefix` | string | `10.10.0.0/26` | private | AzureBastionSubnet prefix of the created hub |
| `HUB_JUMPBOX_SUBNET_PREFIX` | `hubJumpboxSubnetPrefix` | `hub_jumpbox_subnet_prefix` | string | `10.10.1.0/24` | private | Jumpbox subnet prefix of the created hub |
| `DEPLOY_BASTION` | `deployBastion` | `deploy_bastion` | bool | `true` | private | Deploy Azure Bastion in the created hub |
| `DEPLOY_JUMPBOX` | `deployJumpbox` | `deploy_jumpbox` | bool | `true` | private | Deploy a Windows jumpbox in the created hub |
| `JUMPBOX_VM_SIZE` | `jumpboxVmSize` | `jumpbox_vm_size` | string | `Standard_D2s_v4` | private | Jumpbox virtual machine size |
| `JUMPBOX_ADMIN_USERNAME` | `jumpboxAdminUsername` | `jumpbox_admin_username` | string | `contentflowadmin` | private | Jumpbox local administrator user name |
| `JUMPBOX_ADMIN_PASSWORD` | `jumpboxAdminPassword` | `jumpbox_admin_password` | string | *(empty)* | private | Jumpbox local administrator password (the preprovision hook generates JUMPBOX_ADMIN_PASSWORD). Secure parameter. |
| `EXISTING_HUB_VNET_RESOURCE_ID` | `existingHubVnetResourceId` | `existing_hub_vnet_resource_id` | string | *(empty)* | private | Existing hub virtual network resource ID (hubMode = existing) |
| `CONFIGURE_HUB_SIDE` | `configureHubSide` | `configure_hub_side` | bool | `true` | private | Configure the existing hub side: hub-to-workload peering and private DNS links to the hub virtual network (needs network permissions on the hub) |
| `USE_HUB_GATEWAY` | `useHubGateway` | `use_hub_gateway` | bool | `false` | private | Use the existing hub's VPN/ExpressRoute gateway from the workload virtual network |
| `EXISTING_PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID` | `existingPrivateDnsZonesResourceGroupId` | `existing_private_dns_zones_resource_group_id` | string | *(empty)* | private | Resource group ID that holds existing privatelink.* DNS zones (for example the landing zone connectivity resource group). Empty creates the zones in this resource group. |
| `LINK_VNET_TO_EXISTING_PRIVATE_DNS_ZONES` | `linkVnetToExistingPrivateDnsZones` | `link_vnet_to_existing_private_dns_zones` | bool | `true` | private | Link the workload virtual network to the existing private DNS zones (disable when a hub DNS resolver answers for the zones) |
| `HUB_FIREWALL_PRIVATE_IP` | `hubFirewallPrivateIp` | `hub_firewall_private_ip` | string | *(empty)* | private | Private IP of the hub firewall: routes all Container Apps egress through it. Empty uses the platform-managed egress. |

### Container registry

| azd variable | Bicep parameter | Terraform variable | Type | Default | Modes | Description |
|---|---|---|---|---|---|---|
| `ACR_PUBLIC_NETWORK_ACCESS` | `containerRegistryPublicNetworkAccess` | `container_registry_public_network_access` | string | *(empty)* | both | Container Registry public network access. Empty (default): Enabled, so azd remote builds (ACR quick tasks) can push; registry access stays Entra-only and private-mode apps pull through the private endpoint. Disabled: fully private registry; push images from inside the network. Allowed: *(empty)*, `Enabled`, `Disabled`. |

### Observability reuse

| azd variable | Bicep parameter | Terraform variable | Type | Default | Modes | Description |
|---|---|---|---|---|---|---|
| `EXISTING_LOG_ANALYTICS_WORKSPACE_ID` | `existingLogAnalyticsWorkspaceId` | `existing_log_analytics_workspace_id` | string | *(empty)* | both | Resource ID of an existing Log Analytics workspace (optional, a new one is created if not provided) |
| `EXISTING_APP_INSIGHTS_ID` | `existingAppInsightsId` | `existing_app_insights_id` | string | *(empty)* | both | Resource ID of an existing Application Insights component (optional, a new one is created if not provided) |

### AI models

| azd variable | Bicep parameter | Terraform variable | Type | Default | Modes | Description |
|---|---|---|---|---|---|---|
| `AI_MODEL_NAME` | `aiModelName` | `ai_model_name` | string | `gpt-6.1-sol` | both | Chat model deployed for ContentFlow AI executors |
| `AI_MODEL_VERSION` | `aiModelVersion` | `ai_model_version` | string | `2026-09-29` | both | Version of the chat model |
| `AI_MODEL_DEPLOYMENT_NAME` | `aiModelDeploymentName` | `ai_model_deployment_name` | string | *(empty)* | both | Deployment name for the chat model. Defaults to the model name. |
| `AI_MODEL_SKU_NAME` | `aiModelSkuName` | `ai_model_sku_name` | string | `GlobalStandard` | both | Deployment SKU for the chat model |
| `AI_MODEL_CAPACITY` | `aiModelCapacity` | `ai_model_capacity` | int | `100` | both | Chat model deployment capacity (thousands of tokens per minute) |
| `AI_CU_COMPLETION_MODEL_NAME` | `cuCompletionModelName` | `cu_completion_model_name` | string | `gpt-5.2` | both | Completion model deployed for Content Understanding |
| `AI_CU_COMPLETION_MODEL_VERSION` | `cuCompletionModelVersion` | `cu_completion_model_version` | string | `2025-12-11` | both | Version of the Content Understanding completion model |
| `AI_CU_COMPLETION_MODEL_DEPLOYMENT_NAME` | `cuCompletionModelDeploymentName` | `cu_completion_model_deployment_name` | string | *(empty)* | both | Deployment name for the Content Understanding completion model. Defaults to the model name. |
| `AI_CU_COMPLETION_MODEL_SKU_NAME` | `cuCompletionModelSkuName` | `cu_completion_model_sku_name` | string | `GlobalStandard` | both | Deployment SKU for the Content Understanding completion model |
| `AI_CU_COMPLETION_MODEL_CAPACITY` | `cuCompletionModelCapacity` | `cu_completion_model_capacity` | int | `100` | both | Content Understanding completion model capacity (thousands of tokens per minute) |
| `AI_CU_EMBEDDING_MODEL_NAME` | `cuEmbeddingModelName` | `cu_embedding_model_name` | string | `text-embedding-3-large` | both | Embedding model deployed for Content Understanding |
| `AI_CU_EMBEDDING_MODEL_VERSION` | `cuEmbeddingModelVersion` | `cu_embedding_model_version` | string | `1` | both | Version of the Content Understanding embedding model |
| `AI_CU_EMBEDDING_MODEL_DEPLOYMENT_NAME` | `cuEmbeddingModelDeploymentName` | `cu_embedding_model_deployment_name` | string | *(empty)* | both | Deployment name for the Content Understanding embedding model. Defaults to the model name. |
| `AI_CU_EMBEDDING_MODEL_SKU_NAME` | `cuEmbeddingModelSkuName` | `cu_embedding_model_sku_name` | string | `GlobalStandard` | both | Deployment SKU for the Content Understanding embedding model |
| `AI_CU_EMBEDDING_MODEL_CAPACITY` | `cuEmbeddingModelCapacity` | `cu_embedding_model_capacity` | int | `100` | both | Content Understanding embedding model capacity (thousands of tokens per minute) |

### Security, governance and resilience

| azd variable | Bicep parameter | Terraform variable | Type | Default | Modes | Description |
|---|---|---|---|---|---|---|
| `ENTRA_TENANT_ID` | `entraTenantId` | `entra_tenant_id` | string | *(set by the preprovision hook: signed-in tenant)* | both | Microsoft Entra tenant that issues tokens for the API. Defaults to the deployment tenant. |
| `ENTRA_API_CLIENT_ID` | `entraApiClientId` | `entra_api_client_id` | string | *(set by the preprovision hook)* | both | Client (application) ID of the ContentFlow API app registration |
| `ENTRA_WEB_CLIENT_ID` | `entraWebClientId` | `entra_web_client_id` | string | *(empty)* | both | Client (application) ID of the ContentFlow web single-page app registration |
| `AUTH_ALLOWED_CLIENT_APP_IDS` | `authAllowedClientAppIds` | `auth_allowed_client_app_ids` | string | *(empty)* | both | Additional client application IDs approved to call the API (e.g. calling workloads), comma-separated |
| `API_ADDITIONAL_CORS_ORIGINS` | `apiAdditionalCorsOrigins` | `api_additional_cors_origins` | string | *(empty)* | both | Additional browser origins allowed to call the API, comma-separated (the web app origin is always allowed) |
| `PIPELINE_APPROVAL_REQUIRED` | `pipelineApprovalRequired` | `pipeline_approval_required` | bool | `true` | both | Require an approved pipeline revision before execution |
| `PIPELINE_ALLOW_SELF_APPROVAL` | `pipelineAllowSelfApproval` | `pipeline_allow_self_approval` | bool | `false` | both | Allow the author of a pipeline revision to approve it (disables separation of duties) |
| `PIPELINE_AUTHORING_ENABLED` | `pipelineAuthoringEnabled` | `pipeline_authoring_enabled` | bool | `true` | both | Allow pipeline authoring (create, update, approve, delete) through the API |
| `DEPLOYMENT_PROFILE` | `deploymentProfile` | `deployment_profile` | string | `full` | both | Deployment profile: full (API, worker, web, vaults) or api-only (execute-only API surface). Allowed: `full`, `api-only`. |
| `ENABLE_ZONE_REDUNDANCY` | `enableZoneRedundancy` | `enable_zone_redundancy` | bool | `false` | both | Zone redundancy for the Container Apps environment (creates a virtual network in basic mode), Cosmos DB, Storage and the Container Registry. Set it before the first deployment: these settings cannot be changed in place. |
| `COSMOS_ZONE_REDUNDANT` | `cosmosZoneRedundant` | `cosmos_zone_redundant` | string | *(empty)* | both | Cosmos DB zone redundancy override: empty follows enableZoneRedundancy; false where zone-redundant Cosmos DB capacity is not available in the region (request access at https://aka.ms/cosmosdbquota). Allowed: *(empty)*, `true`, `false`. |
| `ZONE_REDUNDANT_MIN_REPLICAS` | `zoneRedundantMinReplicas` | `zone_redundant_min_replicas` | int | `3` | both | Minimum replicas of the API and web apps (and worker) when zone redundancy is enabled (one per zone). Minimum: 2. |
| `RATE_LIMIT_PER_MINUTE` | `rateLimitPerMinute` | `rate_limit_per_minute` | int | `300` | both | Requests per minute allowed per authenticated caller on the API (0 disables the limit). Minimum: 0. |
| `UPLOAD_MAX_FILE_BYTES` | `uploadMaxFileBytes` | `upload_max_file_bytes` | int | `104857600` | both | Maximum size in bytes of each file uploaded through the API. Minimum: 1. |
| `UPLOAD_MAX_FILES` | `uploadMaxFiles` | `upload_max_files` | int | `20` | both | Maximum number of files per upload request. Minimum: 1. |
| `WORKER_MAX_REPLICAS` | `workerMaxReplicas` | `worker_max_replicas` | int | `5` | both | Maximum worker replicas; the worker scales out with the length of the vault task queue. Minimum: 1. |
| `WORKER_QUEUE_LENGTH_PER_REPLICA` | `workerQueueLengthPerReplica` | `worker_queue_length_per_replica` | int | `20` | both | Queued vault tasks per worker replica before the worker scales out (KEDA `azure-queue` rule using the workload identity). Minimum: 1. |
| `ENABLE_CONTAINER_APPS_AUTH` | `enableContainerAppsAuth` | `enable_container_apps_auth` | bool | `true` | both | Enable Container Apps built-in authentication (EasyAuth): Entra ID token validation for the API and sign-in for the web app |
| `EXECUTION_RETENTION_DAYS` | `executionRetentionDays` | `execution_retention_days` | int | `90` | both | Days to retain execution records and result artifacts (0 keeps them indefinitely). Minimum: 0. |
| `ALERT_EMAIL` | `alertEmail` | `alert_email` | string | *(empty)* | both | Email address that receives operational alerts (optional) |
| `KEY_VAULT_ENABLE_PURGE_PROTECTION` | `keyVaultEnablePurgeProtection` | `key_vault_enable_purge_protection` | bool | `true` | both | Enable Key Vault purge protection |

### Container images

| azd variable | Bicep parameter | Terraform variable | Type | Default | Modes | Description |
|---|---|---|---|---|---|---|
| `SERVICE_API_IMAGE_NAME` | `apiImageName` | `api_image_name` | string | *(set by `azd deploy`)* | both | Deployed API image |
| `SERVICE_WORKER_IMAGE_NAME` | `workerImageName` | `worker_image_name` | string | *(set by `azd deploy`)* | both | Deployed worker image |
| `SERVICE_WEB_IMAGE_NAME` | `webImageName` | `web_image_name` | string | *(set by `azd deploy`)* | both | Deployed web image |

The API and worker images include Playwright's headless Chromium (about 300 MB) for the `web_scraper` executor. To
build smaller images when you don't use web scraping, build with `--build-arg INSTALL_BROWSER=false` (for azd, add
`buildArgs: ["INSTALL_BROWSER=false"]` under the service's `docker` section in `azure.yaml`).

### Template parameters without an azd variable

These keep their template defaults unless you edit the parameter mapping (`main.parameters.json` or
`main.tfvars.json`) or the template.

| Bicep parameter | Terraform variable | Type | Default | Description |
|---|---|---|---|---|
| `cosmosDbName` | `cosmos_db_name` | string | `'contentflow'` | Cosmos DB database name |
| `cosmosDBContainerNames` | `local.cosmos_containers` (main.tf) | array | 7 containers (listed below) | Cosmos DB container names to create |
| `docsContainerName` | `docs_container_name` | string | `'content'` | Name of the blob storage container for documents |
| `apiContainerAppTargetPort` | – (8090 in apps.tf) | int | `8090` | API Container App target port |
| `workerContainerAppTargetPort` | – (8099 in apps.tf) | int | `8099` | Worker Container App target port |
| `workerAPIEnabled` | – (`API_ENABLED` in apps.tf) | bool | `true` | Enable API service in worker container app - used for health checks |
| `workerQueueName` | `worker_queue_name` | string | `'contentflow-execution-requests'` | Queue name for worker tasks |
| – | `entra_authority_host` | string | `https://login.microsoftonline.com` | Microsoft Entra authority (Bicep derives it from the cloud environment) |

The template's Cosmos DB containers (all partitioned on `/id`) are `executor_catalog`, `pipelines`, `vaults`,
`pipeline_executions` and `vault_executions` (default TTL `EXECUTION_RETENTION_DAYS × 86400` when that's above 0),
`vault_exec_locks` (per-item TTL enabled, default `-1`) and `vault_crawl_checkpoints`.

### Variables used by the azd hooks (not template parameters)

| Variable | Default | Used by | Description |
|---|---|---|---|
| `ENTRA_SETUP` | `true` | `preprovision`, `postprovision` ([`entra_app_registrations.py`](../infra/scripts/entra_app_registrations.py)) | `false` uses existing app registrations. `ENTRA_API_CLIENT_ID` and `ENTRA_WEB_CLIENT_ID` must then be set, and you add the redirect URIs yourself. |
| `ENTRA_DEPLOYER_ROLES` | `ContentFlow.Admin` | `preprovision` | Comma-separated app roles assigned to the signed-in deploying **user**. A service principal deployer gets no roles. |
| `ENTRA_API_SCOPE` | set by the hook | `preprovision`, web config | `api://<api-client-id>/user_impersonation` |
| `JUMPBOX_ADMIN_PASSWORD` | generated | `preprovision` ([`deployment_prereqs.py`](../infra/scripts/deployment_prereqs.py)) | Generated in private mode with hub mode `create` when it isn't set. Read it with `azd env get-value JUMPBOX_ADMIN_PASSWORD`. |
| `INFRA_PROVIDER` | set on first provision | `preprovision` ([`deployment_prereqs.py`](../infra/scripts/deployment_prereqs.py)) | The infrastructure provider the environment is deployed with (`bicep` or `terraform`), recorded from `azure.yaml` on the first provision (`bicep` for environments provisioned earlier). Provisioning stops when `azure.yaml` selects the other provider. |
| `APPS_USE_PLACEHOLDER_IMAGE` | template output | `postdeploy` ([`finalize_deployment.py`](../infra/scripts/finalize_deployment.py)) | `true` after the first provision. The hook re-provisions once the images exist so that replicas and probes are applied. |

### Useful outputs after provisioning

`azd env get-value <NAME>` returns, among others: `API_ENDPOINT`, `WEB_ENDPOINT`, `WORKER_ENDPOINT`,
`API_CORS_ALLOWED_ORIGINS`, `ENTRA_API_SCOPE`, `AZURE_KEY_VAULT_NAME`, `AZURE_KEY_VAULT_URL`, `COSMOS_DB_ENDPOINT`,
`STORAGE_ACCOUNT_NAME`, `STORAGE_QUEUE_URL`, `APP_CONFIG_ENDPOINT`, `APPLICATIONINSIGHTS_CONNECTION_STRING`,
`MANAGED_IDENTITY_CLIENT_ID`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT_NAME`,
`AZURE_CONTENT_UNDERSTANDING_ENDPOINT`, `CAE_DEFAULT_DOMAIN`, `CAE_STATIC_IP`, `RESOURCE_TOKEN`,
`VNET_RESOURCE_ID` and `HUB_VNET_RESOURCE_ID`. These are the values you need for
[local development](13-local-development.md) against a deployed environment.

## API settings

Field names are exactly the `AppSettings` attributes, and the same names are used as environment variables and
App Configuration key suffixes. Booleans accept `true`, `1`, `yes` or `on` (case-insensitive). Lists are
comma-separated. A value that can't be converted is ignored, and a warning is printed.

**Deployed** shows what the Bicep template sets. "env" means a container environment variable, and "env + AppCS"
means it's also written to App Configuration in basic mode.

### Environment, server and logging

| Name | Type | Default | Deployed | Description |
|---|---|---|---|---|
| `ENVIRONMENT` | string | `production` | `production` (env) | `development`, `dev`, `local` or `test` enable development behavior: interactive docs by default, and `AUTH_ENABLED=false` permitted |
| `API_DOCS_ENABLED` | bool | `false` | – | Serve `/docs`, `/redoc` and `/openapi.json`. Defaults to `true` in development environments unless `API_DOCS_ENABLED` is set in the environment. |
| `API_SERVER_HOST` | string | `0.0.0.0` | `0.0.0.0` (env + AppCS; also image `ENV`) | Bind address when started with `python main.py` |
| `API_SERVER_PORT` | int | `8090` | `8090` (env + AppCS; also image `ENV`) | Port |
| `API_SERVER_WORKERS` | int | `1` | `1` (env + AppCS) | Uvicorn worker processes. Each process runs its own execution runner and in-memory rate limiter. |
| `DEBUG` | bool | `false` | `false` (env) | FastAPI debug mode. With a development `ENVIRONMENT`, it also enables auto-reload in `python main.py`. |
| `LOG_LEVEL` | string | `INFO` | `INFO` (env + AppCS) | `DEBUG` or `INFO`. Any other value means `INFO`. |
| `TITLE`, `VERSION`, `DESCRIPTION` | string | `ContentFlow API`, `0.2.0`, … | – | OpenAPI metadata |

### Authentication and authorization

| Name | Type | Default | Deployed | Description |
|---|---|---|---|---|
| `AUTH_ENABLED` | bool | `true` | `true` (env) | `false` is allowed only in development environments, and the API refuses to start otherwise |
| `AUTH_TENANT_ID` | string | – | `ENTRA_TENANT_ID` (env) | Tenant that issues tokens. Required when auth is enabled. |
| `AUTH_API_CLIENT_ID` | string | – | `ENTRA_API_CLIENT_ID` (env) | API app registration client ID |
| `AUTH_AUDIENCES` | list | `api://<AUTH_API_CLIENT_ID>`, `<AUTH_API_CLIENT_ID>` | derived | Accepted `aud` values |
| `AUTH_ALLOWED_CLIENT_APP_IDS` | list | empty (any client) | web client ID plus `AUTH_ALLOWED_CLIENT_APP_IDS` (env) | Approved calling applications (`azp`/`appid`) |
| `AUTH_REQUIRED_SCOPE` | string | `user_impersonation` | – | Scope required in delegated tokens |
| `AUTH_AUTHORITY_HOST` | string | `https://login.microsoftonline.com` | – | Authority for issuer and signing keys. Change it for sovereign clouds. |

### CORS and request protection

| Name | Type | Default | Deployed | Description |
|---|---|---|---|---|
| `CORS_ALLOW_ORIGINS` | list | empty (CORS off) | web origin + `API_ADDITIONAL_CORS_ORIGINS` (env) | Explicit origin allowlist. `*` and non-HTTP(S) entries are dropped, and trailing `/` is trimmed. |
| `CORS_ALLOW_CREDENTIALS` | bool | `false` | `false` (env) | Allow credentialed CORS requests (not needed for bearer tokens) |
| `MAX_REQUEST_BODY_BYTES` | int | `2097152` | – | Maximum request body (`413` above it). `0` disables the limit. The upload routes are exempt and use the upload limits instead. |
| `UPLOAD_MAX_FILE_BYTES` | int | `104857600` | `UPLOAD_MAX_FILE_BYTES` (env) | Maximum size of each uploaded file (`POST /api/content/uploads`, `POST /api/vaults/{id}/content`) |
| `UPLOAD_MAX_FILES` | int | `20` | `UPLOAD_MAX_FILES` (env) | Maximum files per upload request |
| `RATE_LIMIT_EXECUTE_PER_MINUTE` | int | `30` | – | Executions per caller per minute per replica. `0` disables the limit. |
| `RATE_LIMIT_AUTH_FAILURES_PER_MINUTE` | int | `30` | – | Failed authentications per client IP per minute per replica |
| `RATE_LIMIT_PER_MINUTE` | int | `300` | `RATE_LIMIT_PER_MINUTE` (env) | Requests per authenticated caller per minute per replica on every authenticated route (`429` with `Retry-After`). `0` disables the limit. |

### Deployment profile and governance

| Name | Type | Default | Deployed | Description |
|---|---|---|---|---|
| `FEATURE_VAULTS_ENABLED` | bool | `true` | `true` for profile `full`, `false` for `api-only` (env) | Register the `/api/vaults` routes |
| `FEATURE_PIPELINE_AUTHORING_ENABLED` | bool | `true` | `PIPELINE_AUTHORING_ENABLED` (env) | Allow create, update, approve and delete of pipelines through the API |
| `PIPELINE_APPROVAL_REQUIRED` | bool | `true` | `PIPELINE_APPROVAL_REQUIRED` (env) | Execute only approved revisions (API executions) |
| `PIPELINE_ALLOW_SELF_APPROVAL` | bool | `false` | `PIPELINE_ALLOW_SELF_APPROVAL` (env) | Allow authors to approve their own revisions (disables separation of duties) |

### Execution contract and durable runner

| Name | Type | Default | Deployed | Description |
|---|---|---|---|---|
| `EXECUTION_ALLOWED_PIPELINES` | list | empty (all) | – | Pipeline IDs or names that may be executed |
| `EXECUTION_ALLOWED_CONTENT_SOURCE_TYPES` | list | `azure_blob` | – | Allowed `inputs.content[].id.source_type` values |
| `EXECUTION_ALLOWED_CONTAINERS` | list | `BLOB_STORAGE_CONTAINER_NAME` | derived (`content`) | Allowed blob containers for `azure_blob` content |
| `EXECUTION_MAX_CONTENT_ITEMS` | int | `100` | – | Maximum content items per execution |
| `EXECUTION_RUNNER_ENABLED` | bool | `true` | – | Run the durable runner in this process. Disable it for API-only debugging. Executions then stay `pending`. |
| `EXECUTION_RUNNER_CONCURRENCY` | int | `4` | – | Concurrent executions per runner (per API process) |
| `EXECUTION_LEASE_SECONDS` | int | `60` | – | Lease duration (minimum 5). Renewed every third of the lease. |
| `EXECUTION_POLL_INTERVAL_SECONDS` | float | `2.0` | – | How often the runner looks for claimable work |
| `EXECUTION_MAX_ATTEMPTS` | int | `3` | – | Claims before an execution is abandoned as `failed` |
| `EXECUTION_DRAIN_SECONDS` | int | `240` | `240` (env) | Graceful drain on shutdown. Keep it below the container termination grace period (300 s). |
| `EXECUTION_RETRY_AFTER_SECONDS` | int | `5` | – | `Retry-After` value on `202` and on non-terminal status responses |
| `EXECUTION_MAX_EVENTS` | int | `300` | – | Events stored per execution |
| `EXECUTION_EVENT_MAX_BYTES` | int | `16384` | – | Maximum serialized size of each event's `data` |
| `EXECUTION_INLINE_RESULT_MAX_BYTES` | int | `262144` | – | Largest result returned inline in `outputs.content` |
| `EXECUTION_RESULT_CONTAINER` | string | `BLOB_STORAGE_CONTAINER_NAME` | derived (`content`) | Container for result artifacts |
| `EXECUTION_RESULT_PREFIX` | string | `executions` | `executions` (env) | Blob prefix for result artifacts. The storage lifecycle rule and retention use this prefix. |

### Data stores and integrations

| Name | Type | Default | Deployed | Description |
|---|---|---|---|---|
| `COSMOS_DB_ENDPOINT` | string | – (required) | env + AppCS (common) | Cosmos DB endpoint |
| `COSMOS_DB_NAME` | string | `contentflow` | env + AppCS (common) | Database name |
| `COSMOS_DB_CONTAINER_EXECUTOR_CATALOG` / `_PARTITION_KEY` | string | `executor_catalog` / `/id` | – | |
| `COSMOS_DB_CONTAINER_PIPELINES` / `_PARTITION_KEY` | string | `pipelines` / `/id` | – | |
| `COSMOS_DB_CONTAINER_VAULTS` / `_PARTITION_KEY` | string | `vaults` / `/id` | – | |
| `COSMOS_DB_CONTAINER_PIPELINE_EXECUTIONS` / `_PARTITION_KEY` | string | `pipeline_executions` / `/id` | – | |
| `COSMOS_DB_CONTAINER_BATCH_EXECUTIONS` / `_PARTITION_KEY` | string | `batch_executions` / `/id` | – | Declared but unused. The template doesn't create this container. |
| `BLOB_STORAGE_ACCOUNT_NAME` | string | – (required) | env + AppCS (common) | Storage account for content and result artifacts. If it's empty, no result artifacts are written. |
| `BLOB_STORAGE_CONTAINER_NAME` | string | `content` | env + AppCS (common) | Default content container (created at startup if missing) |
| `STORAGE_ACCOUNT_WORKER_QUEUE_URL` | string | – | env + AppCS (common) | Queue endpoint (used by health checks) |
| `STORAGE_WORKER_QUEUE_NAME` | string | `contentflow-execution-requests` | env + AppCS (common) | Queue name (used by health checks) |
| `WORKER_ENGINE_API_ENDPOINT` | string | `http://localhost:8099` | worker internal URL (env + AppCS) | Worker status endpoint for `GET /api/health/worker` |

The vault-related container names used by the API's vault services (`vault_executions` and
`vault_crawl_checkpoints`) are fixed in code.

### Environment-only variables (API and worker)

| Variable | Deployed | Description |
|---|---|---|
| `AZURE_APP_CONFIG_ENDPOINT` | App Configuration endpoint | Enables App Configuration loading. Leave it empty locally to use only environment variables. |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Application Insights | Enables Azure Monitor OpenTelemetry export for the `contentflow` loggers, including audit events |
| `AZURE_CLIENT_ID` | User-assigned identity client ID | Selects the managed identity in the credential chain |
| AI model variables | see [Library and executor environment variables](#library-and-executor-environment-variables) | Read by executors |

The credential chain used by the API, worker and executors is **Azure CLI → environment (service principal variables) →
managed identity**. Locally, `az login` is enough. In Azure, the managed identity selected by `AZURE_CLIENT_ID` is used.

## Worker settings

Loaded once at start from the environment (and `.env`). Keys marked **AppCS** are then overridden from App
Configuration when `AZURE_APP_CONFIG_ENDPOINT` is set.

| Name | Type | Code default | Deployed | AppCS | Description |
|---|---|---|---|:-:|---|
| `AZURE_APP_CONFIG_ENDPOINT` | string | empty | App Configuration endpoint | | Enables App Configuration |
| `APP_CONFIG_KEY_FILTERS` | list | `contentflow.worker.*` | – | | Key filters in addition to `contentflow.common.*` |
| `WORKER_NAME` | string | `contentflow-worker` | `contentflow-worker` (image `ENV`) | | Name reported by the health API |
| `NUM_PROCESSING_WORKERS` | int | `4` | `4` | ✅ | Content processing processes per replica |
| `NUM_SOURCE_WORKERS` | int | `1` | `2` | ✅ | Source (discovery) processes per replica |
| `STORAGE_ACCOUNT_WORKER_QUEUE_URL` | string | – (required) | queue endpoint | ✅ | Storage queue endpoint |
| `STORAGE_WORKER_QUEUE_NAME` | string | `contentflow-execution-requests` | same | ✅ | Queue name |
| `QUEUE_POLL_INTERVAL_SECONDS` | int | `5` | `5` | ✅ | Pause between receive calls |
| `QUEUE_VISIBILITY_TIMEOUT_SECONDS` | int | `300` | `300` | ✅ | Visibility timeout for received messages; renewed every third of it while a message is held. Also caps the retry back-off. |
| `QUEUE_MAX_MESSAGES` | int | `1` | `1` | ✅ | Messages received per poll per processing process (1–32), processed one at a time while the others are kept invisible |
| `DEFAULT_POLLING_INTERVAL_SECONDS` | int | `300` | `60` | ✅ | Crawl interval when the input executor sets none |
| `SCHEDULER_SLEEP_INTERVAL_SECONDS` | int | `5` | `5` | ✅ | Source worker schedule loop interval |
| `LOCK_TTL_SECONDS` | int | `300` | `300` | ✅ | Age (by Cosmos DB `_ts`) after which a discovery lock that wasn't renewed is taken over |
| `CHECKPOINT_OVERLAP_SECONDS` | int | `5` | `5` | ✅ | The crawl checkpoint is set this many seconds before the crawl start (rounded down to the second), so blobs committed while a crawl starts are found by the next crawl; items already queued inside the overlap aren't queued again ([details](10-worker-and-vaults.md#crawl-checkpoints)). Keep it above the clock difference between the worker and Storage. Minimum: 1. |
| `MAX_TASK_RETRIES` | int | `3` | `3` | ✅ | Retries after the first attempt, with exponential back-off from 30 s; then the record is `failed` and the message goes to `<queue>-poison` if that queue exists (see [Failure handling](10-worker-and-vaults.md#failure-handling)) |
| `TASK_TIMEOUT_SECONDS` | int | `600` | `600` | ✅ | Hard limit per task; the pipeline is cancelled and the task marked `failed` |
| `SHUTDOWN_GRACE_SECONDS` | int | `20` | `90` | ✅ | Time an in-flight task may keep running after a shutdown signal (for example scale-in) before it's released to the queue without using an attempt. Keep it below the app's termination grace period (120 s). |
| `PIPELINE_APPROVAL_REQUIRED` | bool | `true` | `PIPELINE_APPROVAL_REQUIRED` (env) | | Run the approved revision (`approved_yaml`); vaults on unapproved pipelines are skipped. Environment only. |
| `COSMOS_DB_ENDPOINT` | string | – (required) | Cosmos DB endpoint | ✅ | |
| `COSMOS_DB_NAME` | string | `contentflow` | `contentflow` | ✅ | |
| `COSMOS_DB_CONTAINER_PIPELINES` | string | `pipelines` | – | | |
| `COSMOS_DB_CONTAINER_VAULTS` | string | `vaults` | – | | |
| `COSMOS_DB_CONTAINER_VAULT_EXECUTIONS` | string | `vault_executions` | – | | |
| `COSMOS_DB_CONTAINER_VAULT_EXECUTION_LOCKS` | string | `vault_exec_locks` | – | | |
| `COSMOS_DB_CONTAINER_CRAWL_CHECKPOINTS` | string | `vault_crawl_checkpoints` | – | | |
| `BLOB_STORAGE_ACCOUNT_NAME` | string | – (required) | storage account | ✅ | Validated at startup |
| `BLOB_STORAGE_CONTAINER_NAME` | string | `content` | `content` | ✅ | |
| `API_ENABLED` | bool | `true` | `true` | ✅ | Start the health API |
| `API_HOST` | string | `0.0.0.0` | `0.0.0.0` | ✅ | |
| `API_PORT` | int | `8099` | `8099` | ✅ | |
| `LOG_LEVEL` | string | `INFO` | `INFO` | ✅ | `DEBUG` or `INFO` |
| `DEBUG` | bool | `false` | `false` | ✅ | Not used by the worker logic |

Unlike the API, an invalid or out-of-range value in a worker setting stops the worker at startup.

## Web runtime configuration

The web image is built once and configured when the container starts. The entrypoint script
[`docker/15-contentflow-config.envsh`](../contentflow-web/docker/15-contentflow-config.envsh) writes
`/usr/share/nginx/runtime/config.js` (`window.__CONTENTFLOW_CONFIG__`, served at `/config.js`) and exports the values that
[`docker/default.conf.template`](../contentflow-web/docker/default.conf.template) uses for the Content-Security-Policy.
Nothing environment-specific is baked into the bundle, and `/config.js` is served with `expires -1`. The image is
`nginxinc/nginx-unprivileged` and runs as UID 101; the web root is read-only and only the runtime directory is
writable by the nginx user.

| Container variable | `config.js` key | Local Vite variable | Default | Deployed |
|---|---|---|---|---|
| `API_BASE_URL` (falls back to `VITE_API_BASE_URL`) | `apiBaseUrl` | `VITE_API_BASE_URL` | `http://localhost:8090/api/` | `https://<api-host>/api/` |
| `AUTH_ENABLED` | `authEnabled` | `VITE_AUTH_ENABLED` | `true` (anything other than `false` enables sign-in) | `true` |
| `ENTRA_TENANT_ID` | `tenantId` | `VITE_ENTRA_TENANT_ID` | – | `ENTRA_TENANT_ID` |
| `ENTRA_CLIENT_ID` | `clientId` | `VITE_ENTRA_CLIENT_ID` | – | web SPA client ID |
| `ENTRA_API_SCOPE` | `apiScope` | `VITE_ENTRA_API_SCOPE` | – | `api://<api-client-id>/user_impersonation` |
| `ENTRA_AUTHORITY_HOST` | `authorityHost` | `VITE_ENTRA_AUTHORITY_HOST` | `https://login.microsoftonline.com` | default |

Resolution in [`runtimeConfig.ts`](../contentflow-web/src/lib/runtimeConfig.ts): a non-empty `config.js` value wins,
then the `VITE_*` value, then the default. During local development the repository's
[`public/config.js`](../contentflow-web/public/config.js) is an empty object, so the `VITE_*` values from `.env` apply.

With authentication enabled, sign-in needs `tenantId`, `clientId` and `apiScope`. The MSAL redirect URI is the page
origin, and tokens are cached in `sessionStorage`.

The nginx server listens on port 8080 and adds `X-Content-Type-Options`, `X-Frame-Options: DENY`,
`Referrer-Policy: strict-origin-when-cross-origin`, HSTS, `Permissions-Policy`, and this Content-Security-Policy:

```text
default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:;
img-src 'self' data:; connect-src 'self' <API origin> <authority host>; frame-src <authority host>;
worker-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self' <authority host>; frame-ancestors 'none'
```

The Monaco editor, its YAML worker and the fonts are bundled with the app, so the browser needs no CDN access.

The API origin in `connect-src` is derived from `API_BASE_URL`. If the browser must call another origin, change
`API_BASE_URL` and the API's CORS allowlist (`API_ADDITIONAL_CORS_ORIGINS`) together.

## Library and executor environment variables

Executors read these from the process environment of the API (on-demand executions) and the worker (vault
processing). Bicep sets the same values on both container apps.

| Variable | Default | Deployed | Description |
|---|---|---|---|
| `AZURE_OPENAI_ENDPOINT` | – | AI Foundry OpenAI endpoint | Default endpoint for Azure OpenAI executors when an executor has no `endpoint` setting |
| `AZURE_OPENAI_DEPLOYMENT_NAME` | `gpt-6.1-sol` | chat model deployment (`AI_MODEL_DEPLOYMENT_NAME`, or else `AI_MODEL_NAME`) | Default chat deployment. Order: executor `deployment_name` → this variable → `gpt-6.1-sol`. Invalid names and unresolved `${…}` values fall back to the default. |
| `AZURE_OPENAI_RETIRED_DEPLOYMENTS` | `gpt-4.1-mini,gpt-4.1,gpt-4.1-nano` | – | Deployment names treated as retired. Executors that reference them use the deployment default instead, with a warning. Set it to an empty string to disable. |
| `AZURE_CONTENT_UNDERSTANDING_ENDPOINT` | – | AI Foundry Content Understanding endpoint | Default endpoint for Content Understanding executors. Placeholder values containing `<` are ignored. |
| `AZURE_CONTENT_UNDERSTANDING_COMPLETION_MODEL` | `gpt-5.2` | `AI_CU_COMPLETION_MODEL_NAME` | Completion model name |
| `AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT` | the completion model name | deployment name | Also mapped to the `prebuilt-analyzer-completion` and `prebuilt-analyzer-completion-mini` aliases |
| `AZURE_CONTENT_UNDERSTANDING_EMBEDDING_MODEL` | `text-embedding-3-large` | `AI_CU_EMBEDDING_MODEL_NAME` | Embedding model name |
| `AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT` | the embedding model name | deployment name | Also mapped to the `prebuilt-analyzer-embedding` alias |
| `AZURE_KEY_VAULT_URL` (or `AZURE_KEY_VAULT_ENDPOINT`) | – | Key Vault URI | Vault used to resolve `${keyvault:<secret-name>[/<version>]}` settings with the workload identity. Secrets are cached in memory for 5 minutes, and resolution failures fail the executor. |
| `AZURE_CLIENT_ID` | – | managed identity client ID | Managed identity used by the credential chain |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | – | Application Insights | Telemetry export (logs pass through a sensitive-data redaction filter) |

**`${ENV_VAR}` references in pipelines.** An executor setting whose whole value is `${NAME}` resolves to the
environment variable `NAME`, for example `blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"`. The containers already
carry `BLOB_STORAGE_ACCOUNT_NAME`, `COSMOS_DB_ENDPOINT` and the other variables listed above, so pipelines can be
promoted between environments unchanged. If a variable isn't set, the literal `${NAME}` is kept and a warning is
logged. Values from App Configuration **aren't** visible to `${NAME}` references, because they don't change the process
environment. To expose a new variable to pipelines, add it to the container app's environment in Bicep.

The [samples](../contentflow-lib/samples/) use a local `.env`. See
[`samples/.env.example`](../contentflow-lib/samples/.env.example) for variables such as `AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT`
and `AZURE_AI_SEARCH_SERVICE_ACCOUNT_NAME`. Those names are referenced from the sample pipelines' YAML, not read by
the library itself.

## Related documents

- [Deployment guide](03-deployment-guide.md): choosing modes and values
- [Security model](04-security.md): identities, roles and protecting configuration
- [REST API reference](09-api-reference.md) and [Worker and vaults](10-worker-and-vaults.md): behavior these settings control
- [Operations](11-operations.md): changing settings safely in production
- [Local development](13-local-development.md): local `.env` files
