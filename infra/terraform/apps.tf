# ========== CONTAINER APPS ==========

module "container_apps_environment" {
  source                     = "./modules/container-apps-environment"
  name                       = local.names.environment
  location                   = var.location
  resource_group_name        = azurerm_resource_group.main.name
  tags                       = local.tags
  identity_id                = azurerm_user_assigned_identity.workload.id
  log_analytics_workspace_id = module.monitoring.workspace_id
  vnet_integrated            = local.needs_vnet
  infrastructure_subnet_id   = local.container_apps_subnet_id
  internal                   = local.is_private
  zone_redundant             = var.enable_zone_redundancy
  private_dns_linked_vnets   = local.environment_dns_linked_vnets

  # Egress through a hub firewall must be routable while the environment is created
  depends_on = [azapi_resource.hub_to_workload_peering, azapi_resource.workload_to_hub_peering]
}

locals {
  # The environment's private DNS zone is linked to the workload and hub networks
  environment_dns_linked_vnets = local.is_private ? merge(
    { workload = local.vnet_id },
    local.configure_hub ? { hub = local.hub_vnet_id } : {}
  ) : {}

  default_domain = module.container_apps_environment.default_domain
  web_origin     = "https://${local.names.web}.${local.default_domain}"

  api_cors_origins = concat(
    local.is_full_profile ? [local.web_origin] : [],
    [for origin in split(",", var.api_additional_cors_origins) : trimspace(origin) if trimspace(origin) != ""]
  )
  allowed_client_app_ids = [
    for id in concat([var.entra_web_client_id], split(",", var.auth_allowed_client_app_ids)) : trimspace(id) if trimspace(id) != ""
  ]
  entra_api_scope     = "api://${var.entra_api_client_id}/user_impersonation"
  entra_openid_issuer = "${trimsuffix(var.entra_authority_host, "/")}/${local.entra_tenant_id}/v2.0"
  # Zone-redundant deployments keep at least one replica per availability zone
  min_replicas = var.enable_zone_redundancy ? var.zone_redundant_min_replicas : 1

  # ---------- Workload settings ----------
  # Passed to the API and worker as environment variables in both modes. Basic mode also writes them to
  # App Configuration (contentflow.<common|api|worker>.<NAME>), which takes precedence over the environment.
  common_settings = {
    COSMOS_DB_ENDPOINT               = module.cosmos.endpoint
    COSMOS_DB_NAME                   = var.cosmos_db_name
    BLOB_STORAGE_ACCOUNT_NAME        = module.storage.name
    BLOB_STORAGE_CONTAINER_NAME      = var.docs_container_name
    STORAGE_ACCOUNT_WORKER_QUEUE_URL = module.storage.primary_queue_endpoint
    STORAGE_WORKER_QUEUE_NAME        = var.worker_queue_name
  }
  api_settings = {
    API_ENABLED        = "True"
    LOG_LEVEL          = "INFO"
    API_SERVER_HOST    = "0.0.0.0"
    API_SERVER_PORT    = "8090"
    API_SERVER_WORKERS = "1"
    # Internal ingress FQDN of the worker
    WORKER_ENGINE_API_ENDPOINT = local.is_full_profile ? "https://${local.names.worker}.internal.${local.default_domain}" : ""
  }
  worker_settings = {
    NUM_PROCESSING_WORKERS           = "4"
    NUM_SOURCE_WORKERS               = "2"
    LOG_LEVEL                        = "INFO"
    DEBUG                            = "false"
    API_ENABLED                      = "true"
    API_HOST                         = "0.0.0.0"
    API_PORT                         = "8099"
    QUEUE_POLL_INTERVAL_SECONDS      = "5"
    QUEUE_VISIBILITY_TIMEOUT_SECONDS = "300"
    QUEUE_MAX_MESSAGES               = "1"
    MAX_TASK_RETRIES                 = "3"
    TASK_TIMEOUT_SECONDS             = "600"
    DEFAULT_POLLING_INTERVAL_SECONDS = "60"
    SCHEDULER_SLEEP_INTERVAL_SECONDS = "5"
    LOCK_TTL_SECONDS                 = "300"
    # Crawl checkpoints overlap the previous crawl so blobs committed while a crawl starts aren't missed
    CHECKPOINT_OVERLAP_SECONDS = "5"
    # In-flight work may finish on scale-in before being released; keep below the termination grace period (120)
    SHUTDOWN_GRACE_SECONDS = "90"
  }
  app_config_key_values = merge(
    { for key, value in local.common_settings : "contentflow.common.${key}" => value },
    { for key, value in local.api_settings : "contentflow.api.${key}" => value },
    { for key, value in local.worker_settings : "contentflow.worker.${key}" => value },
    { sentinel = "1" }
  )

  # Security-relevant API settings: environment only (the API ignores them in App Configuration)
  api_security_settings = {
    ENVIRONMENT                        = "production"
    AUTH_ENABLED                       = "true"
    AUTH_TENANT_ID                     = local.entra_tenant_id
    AUTH_API_CLIENT_ID                 = var.entra_api_client_id
    AUTH_ALLOWED_CLIENT_APP_IDS        = join(",", local.allowed_client_app_ids)
    PIPELINE_APPROVAL_REQUIRED         = tostring(var.pipeline_approval_required)
    PIPELINE_ALLOW_SELF_APPROVAL       = tostring(var.pipeline_allow_self_approval)
    FEATURE_VAULTS_ENABLED             = tostring(local.is_full_profile)
    FEATURE_PIPELINE_AUTHORING_ENABLED = tostring(var.pipeline_authoring_enabled)
    EXECUTION_RESULT_PREFIX            = local.artifacts_prefix
    EXECUTION_DRAIN_SECONDS            = "240"
    DEBUG                              = "false"
    CORS_ALLOW_CREDENTIALS             = "false"
    CORS_ALLOW_ORIGINS                 = join(",", local.api_cors_origins)
    RATE_LIMIT_PER_MINUTE              = tostring(var.rate_limit_per_minute)
    UPLOAD_MAX_FILE_BYTES              = tostring(var.upload_max_file_bytes)
    UPLOAD_MAX_FILES                   = tostring(var.upload_max_files)
  }

  # Shared by the API and the worker: platform endpoints and the model deployments used by the AI executors
  platform_settings = {
    AZURE_APP_CONFIG_ENDPOINT                         = module.app_config.endpoint
    APPLICATIONINSIGHTS_CONNECTION_STRING             = module.monitoring.app_insights_connection_string
    AZURE_CLIENT_ID                                   = azurerm_user_assigned_identity.workload.client_id
    AZURE_KEY_VAULT_URL                               = module.key_vault.vault_uri
    AZURE_OPENAI_ENDPOINT                             = module.ai_foundry.openai_endpoint
    AZURE_OPENAI_DEPLOYMENT_NAME                      = coalesce(var.ai_model_deployment_name, var.ai_model_name)
    AZURE_CONTENT_UNDERSTANDING_ENDPOINT              = module.ai_foundry.content_understanding_endpoint
    AZURE_CONTENT_UNDERSTANDING_COMPLETION_MODEL      = var.cu_completion_model_name
    AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT = coalesce(var.cu_completion_model_deployment_name, var.cu_completion_model_name)
    AZURE_CONTENT_UNDERSTANDING_EMBEDDING_MODEL       = var.cu_embedding_model_name
    AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT  = coalesce(var.cu_embedding_model_deployment_name, var.cu_embedding_model_name)
  }

  # ---------- Container Apps authentication (EasyAuth) ----------
  # API: the platform rejects requests without a valid Entra token for the API (the app still validates tokens and roles)
  api_auth_config = !var.enable_container_apps_auth ? null : {
    platform         = { enabled = true }
    globalValidation = { unauthenticatedClientAction = "Return401", excludedPaths = ["/", "/healthz", "/readyz"] }
    httpSettings     = { requireHttps = true }
    login            = { tokenStore = { enabled = false } }
    identityProviders = {
      azureActiveDirectory = {
        enabled      = true
        registration = { clientId = var.entra_api_client_id, openIdIssuer = local.entra_openid_issuer }
        validation = merge(
          { allowedAudiences = ["api://${var.entra_api_client_id}", var.entra_api_client_id] },
          length(local.allowed_client_app_ids) > 0 ? { defaultAuthorizationPolicy = { allowedApplications = local.allowed_client_app_ids } } : {}
        )
      }
    }
  }
  # Web: users sign in before the single-page app is served (ID token flow; no client secret)
  web_auth_config = !var.enable_container_apps_auth || var.entra_web_client_id == "" ? null : {
    platform         = { enabled = true }
    globalValidation = { unauthenticatedClientAction = "RedirectToLoginPage", redirectToProvider = "azureactivedirectory" }
    httpSettings     = { requireHttps = true }
    login            = { tokenStore = { enabled = false }, preserveUrlFragmentsForLogins = true }
    identityProviders = {
      azureActiveDirectory = {
        enabled      = true
        registration = { clientId = var.entra_web_client_id, openIdIssuer = local.entra_openid_issuer }
        validation   = { allowedAudiences = [var.entra_web_client_id] }
      }
    }
  }
}

# The apps start after the registry roles and, in private mode, after the private endpoints and the environment's
# private DNS (the registry and the dependencies are only reachable through their private endpoints)
module "api" {
  source              = "./modules/container-app"
  name                = local.names.api
  location            = var.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = merge(local.tags, { azd-service-name = "api" })
  environment_id      = module.container_apps_environment.id
  registry_server     = module.container_registry.login_server
  identity_id         = azurerm_user_assigned_identity.workload.id
  image               = var.api_image_name
  target_port         = 8090
  # Browser clients call the API directly; in private mode the environment itself is internal
  external_ingress     = true
  cors_allowed_origins = local.api_cors_origins
  auth_config          = local.api_auth_config
  startup_probe_path   = "/healthz"
  liveness_probe_path  = "/healthz"
  readiness_probe_path = "/readyz"
  # Graceful drain of in-flight executions on scale-in and revision changes (EXECUTION_DRAIN_SECONDS)
  termination_grace_period_seconds = 300
  cpu                              = 2
  memory                           = "4Gi"
  min_replicas                     = local.min_replicas
  max_replicas                     = max(local.min_replicas, 2)
  env                              = merge(local.platform_settings, local.api_security_settings, local.common_settings, local.api_settings)

  depends_on = [module.container_registry, module.container_apps_environment, azurerm_private_endpoint.this]
}

module "worker" {
  count               = local.is_full_profile ? 1 : 0
  source              = "./modules/container-app"
  name                = local.names.worker
  location            = var.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = merge(local.tags, { azd-service-name = "worker" })
  environment_id      = module.container_apps_environment.id
  registry_server     = module.container_registry.login_server
  identity_id         = azurerm_user_assigned_identity.workload.id
  image               = var.worker_image_name
  target_port         = 8099
  # Health and status endpoints are only reachable inside the Container Apps environment
  external_ingress                 = false
  liveness_probe_path              = "/health"
  termination_grace_period_seconds = 120
  cpu                              = 2
  memory                           = "4Gi"
  min_replicas                     = local.min_replicas
  max_replicas                     = max(local.min_replicas, var.worker_max_replicas)
  # Scale processing capacity with the backlog of vault tasks
  queue_scale_rule = {
    account_name = module.storage.name
    queue_name   = var.worker_queue_name
    queue_length = var.worker_queue_length_per_replica
  }
  env = merge(local.platform_settings, local.common_settings, local.worker_settings, {
    # Governance settings are environment-only
    PIPELINE_APPROVAL_REQUIRED = tostring(var.pipeline_approval_required)
  })

  depends_on = [module.container_registry, module.container_apps_environment, azurerm_private_endpoint.this]
}

module "web" {
  count                = local.is_full_profile ? 1 : 0
  source               = "./modules/container-app"
  name                 = local.names.web
  location             = var.location
  resource_group_name  = azurerm_resource_group.main.name
  tags                 = merge(local.tags, { azd-service-name = "web" })
  environment_id       = module.container_apps_environment.id
  registry_server      = module.container_registry.login_server
  identity_id          = azurerm_user_assigned_identity.web[0].id
  image                = var.web_image_name
  target_port          = 8080
  external_ingress     = true
  auth_config          = local.web_auth_config
  liveness_probe_path  = "/"
  readiness_probe_path = "/"
  cpu                  = 1
  memory               = "2Gi"
  min_replicas         = local.min_replicas
  max_replicas         = local.min_replicas
  # Rendered into /config.js and the nginx Content-Security-Policy at container start
  env = {
    API_BASE_URL    = "https://${module.api.fqdn}/api/"
    AUTH_ENABLED    = "true"
    ENTRA_TENANT_ID = local.entra_tenant_id
    ENTRA_CLIENT_ID = var.entra_web_client_id
    ENTRA_API_SCOPE = local.entra_api_scope
  }

  depends_on = [module.container_registry, module.container_apps_environment, azurerm_private_endpoint.this]
}
