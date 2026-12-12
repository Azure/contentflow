# ContentFlow - Terraform deployment (same architecture and azd variables as infra/bicep).
# Deployment modes (deployment_mode):
#   basic   - public service endpoints protected by Entra ID, RBAC and Container Apps authentication
#   private - workload virtual network (created or existing), private endpoints for every PaaS dependency, an
#             internal Container Apps environment, and a hub network that is created (Bastion + jumpbox) or
#             reused (existing Azure Landing Zone hub: peering and central private DNS zones)
#
# Files: main.tf (core resources), network.tf (networking), apps.tf (Container Apps), outputs.tf (azd outputs)

data "azurerm_client_config" "current" {}

locals {
  is_private        = var.deployment_mode == "private"
  is_full_profile   = var.deployment_profile == "full"
  needs_vnet        = local.is_private || var.enable_zone_redundancy
  create_hub        = local.is_private && var.hub_mode == "create"
  use_existing_hub  = local.is_private && var.hub_mode == "existing"
  configure_hub     = local.create_hub || (local.use_existing_hub && var.configure_hub_side)
  public_access     = !local.is_private
  deployer_id       = data.azurerm_client_config.current.object_id
  entra_tenant_id   = var.entra_tenant_id != "" ? var.entra_tenant_id : data.azurerm_client_config.current.tenant_id
  foundry_location  = var.foundry_location != "" ? var.foundry_location : var.location
  cosmos_zone_redun = var.cosmos_zone_redundant == "" ? var.enable_zone_redundancy : var.cosmos_zone_redundant == "true"
  artifacts_prefix  = "executions"

  # Unique, stable suffix for globally unique resource names
  resource_token = substr(sha1("${data.azurerm_client_config.current.subscription_id}/${var.environment_name}/${var.location}"), 0, 13)

  names = {
    resource_group = var.resource_group_name != "" ? var.resource_group_name : "rg-${var.environment_name}"
    identity       = "id-${local.resource_token}"
    web_identity   = "id-web-${local.resource_token}"
    log_analytics  = "log-${local.resource_token}"
    app_insights   = "appi-${local.resource_token}"
    storage        = substr("st${local.resource_token}", 0, 24)
    cosmos         = "cosmos-${local.resource_token}"
    app_config     = "appcs-${local.resource_token}"
    registry       = "cr${local.resource_token}"
    key_vault      = "kv-${local.resource_token}"
    ai_foundry     = "aif-${local.resource_token}"
    environment    = "cae-${local.resource_token}"
    api            = "api-${local.resource_token}"
    worker         = "worker-${local.resource_token}"
    web            = "web-${local.resource_token}"
    vnet           = "vnet-${local.resource_token}"
    hub_vnet       = "vnet-hub-${local.resource_token}"
    jumpbox        = "vm-jump-${substr(local.resource_token, 0, 6)}"
  }

  tags = {
    azd-env-name   = var.environment_name
    application    = "contentflow"
    deploymentMode = var.deployment_mode
  }

  # Workload identity, plus the deploying user for data access during setup and troubleshooting
  workload_principal = { workload = azurerm_user_assigned_identity.workload.principal_id }

  # Cosmos DB containers (partitioned on /id). Execution records expire after the retention period;
  # vault_exec_locks enables per-item TTL so stale locks expire by their own ttl field.
  execution_ttl = var.execution_retention_days > 0 ? var.execution_retention_days * 86400 : null
  cosmos_containers = {
    executor_catalog        = { partition_key = "/id" }
    pipelines               = { partition_key = "/id" }
    vaults                  = { partition_key = "/id" }
    pipeline_executions     = { partition_key = "/id", default_ttl = local.execution_ttl }
    vault_exec_locks        = { partition_key = "/id", default_ttl = -1 }
    vault_crawl_checkpoints = { partition_key = "/id" }
    vault_executions        = { partition_key = "/id", default_ttl = local.execution_ttl }
  }
}

resource "azurerm_resource_group" "main" {
  name     = local.names.resource_group
  location = var.location
  tags     = local.tags
}

# ========== IDENTITIES ==========
# Workload identity: API and worker (data-plane access to the PaaS services)
resource "azurerm_user_assigned_identity" "workload" {
  name                = local.names.identity
  location            = var.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.tags
}

# Web front end: only pulls its image (no data-plane access)
resource "azurerm_user_assigned_identity" "web" {
  count               = local.is_full_profile ? 1 : 0
  name                = local.names.web_identity
  location            = var.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.tags
}

# ========== OBSERVABILITY ==========
module "monitoring" {
  source                              = "./modules/monitoring"
  location                            = var.location
  resource_group_name                 = azurerm_resource_group.main.name
  tags                                = local.tags
  log_analytics_workspace_name        = local.names.log_analytics
  app_insights_name                   = local.names.app_insights
  existing_log_analytics_workspace_id = var.existing_log_analytics_workspace_id
  existing_app_insights_id            = var.existing_app_insights_id
  metrics_publisher_principal_id      = azurerm_user_assigned_identity.workload.principal_id
  alert_name_prefix                   = "contentflow-${local.resource_token}"
  alert_email                         = var.alert_email
}

# ========== DATA SERVICES ==========
module "storage" {
  source                         = "./modules/storage"
  name                           = local.names.storage
  location                       = var.location
  resource_group_name            = azurerm_resource_group.main.name
  tags                           = local.tags
  zone_redundant                 = var.enable_zone_redundancy
  public_network_access_enabled  = local.public_access
  container_name                 = var.docs_container_name
  queue_name                     = var.worker_queue_name
  log_analytics_workspace_id     = module.monitoring.workspace_id
  retention_days                 = var.execution_retention_days
  artifacts_prefix               = local.artifacts_prefix
  data_contributor_principal_ids = merge(local.workload_principal, { deployer = local.deployer_id })
}

module "cosmos" {
  source                         = "./modules/cosmos"
  name                           = local.names.cosmos
  location                       = var.location
  resource_group_name            = azurerm_resource_group.main.name
  tags                           = local.tags
  database_name                  = var.cosmos_db_name
  containers                     = local.cosmos_containers
  zone_redundant                 = local.cosmos_zone_redun
  public_network_access_enabled  = local.public_access
  data_contributor_principal_ids = merge(local.workload_principal, var.principal_id != "" ? { deployer = var.principal_id } : {})
}

module "key_vault" {
  source                        = "./modules/key-vault"
  name                          = local.names.key_vault
  location                      = var.location
  resource_group_name           = azurerm_resource_group.main.name
  tags                          = local.tags
  tenant_id                     = data.azurerm_client_config.current.tenant_id
  purge_protection_enabled      = var.key_vault_enable_purge_protection
  public_network_access_enabled = local.public_access
  log_analytics_workspace_id    = module.monitoring.workspace_id
  secrets_user_principal_ids    = local.workload_principal
  secrets_officer_principal_id  = local.deployer_id
}

module "app_config" {
  source                        = "./modules/app-config"
  name                          = local.names.app_config
  location                      = var.location
  resource_group_name           = azurerm_resource_group.main.name
  tags                          = local.tags
  public_network_access_enabled = local.public_access
  data_reader_principal_ids     = local.workload_principal
  data_owner_principal_id       = local.deployer_id
  # The workload settings (see apps.tf); in private mode the store isn't reachable from outside the network
  key_values = local.is_private ? {} : local.app_config_key_values
}

module "container_registry" {
  source              = "./modules/container-registry"
  name                = local.names.registry
  location            = var.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.tags
  sku                 = local.is_private ? "Premium" : "Standard"
  zone_redundant      = var.enable_zone_redundancy
  # azd remote builds run as ACR quick tasks, which push over the public endpoint (Entra-only)
  public_network_access_enabled = var.container_registry_public_network_access != "Disabled"
  allow_tasks_network_bypass    = local.is_private
  pull_principal_ids            = merge(local.workload_principal, local.is_full_profile ? { web = azurerm_user_assigned_identity.web[0].principal_id } : {})
}

# ========== AI FOUNDRY ==========
module "ai_foundry" {
  source                        = "./modules/ai-foundry"
  name                          = local.names.ai_foundry
  location                      = local.foundry_location
  resource_group_name           = azurerm_resource_group.main.name
  tags                          = local.tags
  public_network_access_enabled = local.public_access
  ai_user_principal_ids         = local.workload_principal
  model_deployments = {
    chat = {
      name     = coalesce(var.ai_model_deployment_name, var.ai_model_name)
      model    = var.ai_model_name
      version  = var.ai_model_version
      sku      = var.ai_model_sku_name
      capacity = var.ai_model_capacity
    }
    cu_completion = {
      name     = coalesce(var.cu_completion_model_deployment_name, var.cu_completion_model_name)
      model    = var.cu_completion_model_name
      version  = var.cu_completion_model_version
      sku      = var.cu_completion_model_sku_name
      capacity = var.cu_completion_model_capacity
    }
    cu_embedding = {
      name     = coalesce(var.cu_embedding_model_deployment_name, var.cu_embedding_model_name)
      model    = var.cu_embedding_model_name
      version  = var.cu_embedding_model_version
      sku      = var.cu_embedding_model_sku_name
      capacity = var.cu_embedding_model_capacity
    }
  }
  create_private_endpoint    = local.is_private
  private_endpoint_subnet_id = local.private_endpoint_subnet_id
  private_dns_zone_ids = local.is_private ? [
    module.private_dns[0].zone_ids.cognitive_services,
    module.private_dns[0].zone_ids.openai,
    module.private_dns[0].zone_ids.ai_services,
  ] : []
}
