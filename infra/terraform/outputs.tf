# Outputs become azd environment values (same names as the Bicep template; the azd hooks and the apps rely on them)

output "DEPLOYMENT_MODE" {
  value = var.deployment_mode
}

output "AZURE_LOCATION" {
  value = var.location
}

output "AZURE_TENANT_ID" {
  value = data.azurerm_client_config.current.tenant_id
}

output "AZURE_RESOURCE_GROUP" {
  value = azurerm_resource_group.main.name
}

# Container Registry (azd builds and pushes the images here)
output "AZURE_CONTAINER_REGISTRY_ENDPOINT" {
  value = module.container_registry.login_server
}

output "AZURE_CONTAINER_REGISTRY_NAME" {
  value = module.container_registry.name
}

# Service endpoints
output "API_ENDPOINT" {
  value = "https://${module.api.fqdn}"
}

output "WORKER_ENDPOINT" {
  value = local.is_full_profile ? "https://${module.worker[0].fqdn}" : ""
}

output "WEB_ENDPOINT" {
  value = local.is_full_profile ? "https://${module.web[0].fqdn}" : ""
}

output "API_CORS_ALLOWED_ORIGINS" {
  value = join(",", local.api_cors_origins)
}

output "DEPLOYMENT_PROFILE" {
  value = var.deployment_profile
}

output "ZONE_REDUNDANCY_ENABLED" {
  value = var.enable_zone_redundancy
}

# True while an app runs the placeholder image; the postdeploy hook then re-provisions to apply replicas and probes
output "APPS_USE_PLACEHOLDER_IMAGE" {
  value = var.api_image_name == "" || (local.is_full_profile && (var.worker_image_name == "" || var.web_image_name == ""))
}

output "CONTAINER_APPS_AUTH_ENABLED" {
  value = var.enable_container_apps_auth
}

# Security
output "AZURE_KEY_VAULT_NAME" {
  value = module.key_vault.name
}

output "AZURE_KEY_VAULT_URL" {
  value = module.key_vault.vault_uri
}

output "ENTRA_API_SCOPE" {
  value = local.entra_api_scope
}

# Data services
output "COSMOS_DB_ENDPOINT" {
  value = module.cosmos.endpoint
}

output "COSMOS_DB_NAME" {
  value = var.cosmos_db_name
}

output "STORAGE_ACCOUNT_NAME" {
  value = module.storage.name
}

output "STORAGE_QUEUE_URL" {
  value = module.storage.primary_queue_endpoint
}

output "STORAGE_QUEUE_NAME" {
  value = var.worker_queue_name
}

output "APP_CONFIG_ENDPOINT" {
  value = module.app_config.endpoint
}

output "APP_CONFIG_NAME" {
  value = module.app_config.name
}

output "APPLICATIONINSIGHTS_CONNECTION_STRING" {
  value = module.monitoring.app_insights_connection_string
}

# Managed identity
output "MANAGED_IDENTITY_CLIENT_ID" {
  value = azurerm_user_assigned_identity.workload.client_id
}

output "MANAGED_IDENTITY_PRINCIPAL_ID" {
  value = azurerm_user_assigned_identity.workload.principal_id
}

# AI Foundry
output "AZURE_AI_FOUNDRY_LOCATION" {
  value = local.foundry_location
}

output "AI_PROJECT_NAME" {
  value = module.ai_foundry.project_name
}

output "AI_SERVICES_NAME" {
  value = module.ai_foundry.name
}

output "AZURE_OPENAI_ENDPOINT" {
  value = module.ai_foundry.openai_endpoint
}

output "AZURE_OPENAI_DEPLOYMENT_NAME" {
  value = local.platform_settings.AZURE_OPENAI_DEPLOYMENT_NAME
}

output "AZURE_CONTENT_UNDERSTANDING_ENDPOINT" {
  value = module.ai_foundry.content_understanding_endpoint
}

output "AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT" {
  value = local.platform_settings.AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT
}

output "AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT" {
  value = local.platform_settings.AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT
}

# Network
output "VNET_RESOURCE_ID" {
  value = local.vnet_id
}

output "CONTAINER_APPS_SUBNET_ID" {
  value = local.container_apps_subnet_id
}

output "PRIVATE_ENDPOINT_SUBNET_ID" {
  value = local.private_endpoint_subnet_id
}

output "HUB_VNET_RESOURCE_ID" {
  value = local.hub_vnet_id
}

output "BASTION_NAME" {
  value = local.create_hub ? module.hub[0].bastion_name : ""
}

output "JUMPBOX_VM_NAME" {
  value = local.create_hub ? module.hub[0].jumpbox_vm_name : ""
}

output "PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID" {
  value = !local.is_private ? "" : (local.reuse_private_dns_zones ? var.existing_private_dns_zones_resource_group_id : azurerm_resource_group.main.id)
}

# Container Apps environment (for example to publish the internal environment through an Application Gateway)
output "CAE_STATIC_IP" {
  value = module.container_apps_environment.static_ip
}

output "CAE_DEFAULT_DOMAIN" {
  value = module.container_apps_environment.default_domain
}

output "RESOURCE_TOKEN" {
  value = local.resource_token
}
