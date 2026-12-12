# Input variables. azd fills them from the azd environment through main.tfvars.json (same azd variables as Bicep).

# ========== ENVIRONMENT ==========
variable "environment_name" {
  description = "Name of the azd environment, used in resource names and tags"
  type        = string
}

variable "location" {
  description = "Primary location for all resources"
  type        = string
}

variable "resource_group_name" {
  description = "Resource group to create. Empty uses rg-<environment_name>."
  type        = string
  default     = ""
}

variable "foundry_location" {
  description = "Location for the AI Foundry account. Empty uses location."
  type        = string
  default     = ""
}

variable "principal_id" {
  description = "Object ID of the user running the deployment (granted data access to Cosmos DB)"
  type        = string
  default     = ""
}

variable "deployment_mode" {
  description = "basic (public endpoints protected by Entra ID) or private (private networking)"
  type        = string
  default     = "basic"
  validation {
    condition     = contains(["basic", "private"], var.deployment_mode)
    error_message = "deployment_mode must be basic or private."
  }
}

variable "deployment_profile" {
  description = "full (API, worker, web, vaults) or api-only (execute-only API surface)"
  type        = string
  default     = "full"
  validation {
    condition     = contains(["full", "api-only"], var.deployment_profile)
    error_message = "deployment_profile must be full or api-only."
  }
}

# ========== WORKLOAD NETWORK ==========
# Used by private mode, and by basic mode with zone redundancy (a zone-redundant Container Apps environment needs
# a virtual network). An existing virtual network must be in the deployment subscription and region.
variable "existing_vnet_resource_id" {
  description = "Existing workload virtual network resource ID. Empty creates a virtual network."
  type        = string
  default     = ""
}

variable "create_subnets_in_existing_vnet" {
  description = "Create the ContentFlow subnets in the existing virtual network (false: they must already exist)"
  type        = bool
  default     = false
}

variable "vnet_address_prefix" {
  description = "Address space of the created workload virtual network"
  type        = string
  default     = "10.20.0.0/22"
}

variable "container_apps_subnet_name" {
  description = "Container Apps environment infrastructure subnet name"
  type        = string
  default     = "snet-container-apps"
}

variable "container_apps_subnet_prefix" {
  description = "Container Apps subnet prefix (at least /27, delegated to Microsoft.App/environments)"
  type        = string
  default     = "10.20.0.0/23"
}

variable "private_endpoint_subnet_name" {
  description = "Private endpoint subnet name (private mode)"
  type        = string
  default     = "snet-private-endpoints"
}

variable "private_endpoint_subnet_prefix" {
  description = "Private endpoint subnet prefix (private mode)"
  type        = string
  default     = "10.20.2.0/24"
}

variable "vnet_dns_servers" {
  description = "Custom DNS servers for the created workload virtual network, comma-separated. Empty uses Azure DNS."
  type        = string
  default     = ""
}

# ========== HUB NETWORK (private mode) ==========
variable "hub_mode" {
  description = "create (new hub with optional Bastion and jumpbox), existing (reuse an Azure Landing Zone hub) or none"
  type        = string
  default     = "create"
  validation {
    condition     = contains(["create", "existing", "none"], var.hub_mode)
    error_message = "hub_mode must be create, existing or none."
  }
}

variable "hub_vnet_address_prefix" {
  description = "Address space of the created hub virtual network"
  type        = string
  default     = "10.10.0.0/22"
}

variable "hub_bastion_subnet_prefix" {
  description = "AzureBastionSubnet prefix of the created hub"
  type        = string
  default     = "10.10.0.0/26"
}

variable "hub_jumpbox_subnet_prefix" {
  description = "Jumpbox subnet prefix of the created hub"
  type        = string
  default     = "10.10.1.0/24"
}

variable "deploy_bastion" {
  description = "Deploy Azure Bastion in the created hub"
  type        = bool
  default     = true
}

variable "deploy_jumpbox" {
  description = "Deploy a Windows jumpbox in the created hub"
  type        = bool
  default     = true
}

variable "jumpbox_vm_size" {
  description = "Jumpbox virtual machine size"
  type        = string
  default     = "Standard_D2s_v4"
}

variable "jumpbox_admin_username" {
  description = "Jumpbox local administrator user name"
  type        = string
  default     = "contentflowadmin"
}

variable "jumpbox_admin_password" {
  description = "Jumpbox local administrator password (the preprovision hook generates JUMPBOX_ADMIN_PASSWORD)"
  type        = string
  default     = ""
  sensitive   = true
}

variable "existing_hub_vnet_resource_id" {
  description = "Existing hub virtual network resource ID (hub_mode = existing); it can be in another subscription"
  type        = string
  default     = ""
}

variable "configure_hub_side" {
  description = "Configure the existing hub side: hub-to-workload peering and private DNS links (needs permissions on the hub)"
  type        = bool
  default     = true
}

variable "use_hub_gateway" {
  description = "Use the existing hub's VPN/ExpressRoute gateway from the workload virtual network"
  type        = bool
  default     = false
}

variable "existing_private_dns_zones_resource_group_id" {
  description = "Resource group ID that holds existing privatelink.* DNS zones. Empty creates the zones in this resource group."
  type        = string
  default     = ""
}

variable "link_vnet_to_existing_private_dns_zones" {
  description = "Link the workload virtual network to the existing private DNS zones (disable when a hub DNS resolver answers for them)"
  type        = bool
  default     = true
}

variable "hub_firewall_private_ip" {
  description = "Private IP of the hub firewall: routes all Container Apps egress through it. Empty uses platform egress."
  type        = string
  default     = ""
}

variable "container_registry_public_network_access" {
  description = "Empty or Enabled: registry public endpoint stays on (Entra-only) so azd remote builds can push. Disabled: fully private."
  type        = string
  default     = ""
  validation {
    condition     = contains(["", "Enabled", "Disabled"], var.container_registry_public_network_access)
    error_message = "container_registry_public_network_access must be empty, Enabled or Disabled."
  }
}

# ========== OBSERVABILITY REUSE ==========
variable "existing_log_analytics_workspace_id" {
  description = "Resource ID of an existing Log Analytics workspace. Empty creates one."
  type        = string
  default     = ""
}

variable "existing_app_insights_id" {
  description = "Resource ID of an existing Application Insights component. Empty creates one."
  type        = string
  default     = ""
}

# ========== APPLICATION ==========
variable "cosmos_db_name" {
  description = "Cosmos DB database name"
  type        = string
  default     = "contentflow"
}

variable "docs_container_name" {
  description = "Blob container for documents and execution artifacts"
  type        = string
  default     = "content"
}

variable "worker_queue_name" {
  description = "Storage queue for vault processing tasks"
  type        = string
  default     = "contentflow-execution-requests"
}

variable "api_image_name" {
  description = "Deployed API image (azd sets SERVICE_API_IMAGE_NAME after the first deploy)"
  type        = string
  default     = ""
}

variable "worker_image_name" {
  description = "Deployed worker image (SERVICE_WORKER_IMAGE_NAME)"
  type        = string
  default     = ""
}

variable "web_image_name" {
  description = "Deployed web image (SERVICE_WEB_IMAGE_NAME)"
  type        = string
  default     = ""
}

# ========== AI MODELS ==========
variable "ai_model_name" {
  description = "Chat model used by the AI executors"
  type        = string
  default     = "gpt-6.1-sol"
}

variable "ai_model_version" {
  description = "Version of the chat model"
  type        = string
  default     = "2026-09-29"
}

variable "ai_model_deployment_name" {
  description = "Deployment name of the chat model. Empty uses the model name."
  type        = string
  default     = ""
}

variable "ai_model_sku_name" {
  description = "Deployment SKU of the chat model"
  type        = string
  default     = "GlobalStandard"
}

variable "ai_model_capacity" {
  description = "Chat model capacity (thousands of tokens per minute)"
  type        = number
  default     = 100
}

variable "cu_completion_model_name" {
  description = "Completion model for Content Understanding"
  type        = string
  default     = "gpt-5.2"
}

variable "cu_completion_model_version" {
  description = "Version of the Content Understanding completion model"
  type        = string
  default     = "2025-12-11"
}

variable "cu_completion_model_deployment_name" {
  description = "Deployment name of the Content Understanding completion model. Empty uses the model name."
  type        = string
  default     = ""
}

variable "cu_completion_model_sku_name" {
  description = "Deployment SKU of the Content Understanding completion model"
  type        = string
  default     = "GlobalStandard"
}

variable "cu_completion_model_capacity" {
  description = "Content Understanding completion model capacity (thousands of tokens per minute)"
  type        = number
  default     = 100
}

variable "cu_embedding_model_name" {
  description = "Embedding model for Content Understanding"
  type        = string
  default     = "text-embedding-3-large"
}

variable "cu_embedding_model_version" {
  description = "Version of the Content Understanding embedding model"
  type        = string
  default     = "1"
}

variable "cu_embedding_model_deployment_name" {
  description = "Deployment name of the Content Understanding embedding model. Empty uses the model name."
  type        = string
  default     = ""
}

variable "cu_embedding_model_sku_name" {
  description = "Deployment SKU of the Content Understanding embedding model"
  type        = string
  default     = "GlobalStandard"
}

variable "cu_embedding_model_capacity" {
  description = "Content Understanding embedding model capacity (thousands of tokens per minute)"
  type        = number
  default     = 100
}

# ========== SECURITY AND GOVERNANCE ==========
# The preprovision hook (infra/scripts/entra_app_registrations.py) creates the app registrations.
variable "entra_tenant_id" {
  description = "Tenant that issues tokens for the API. Empty uses the deployment tenant."
  type        = string
  default     = ""
}

variable "entra_authority_host" {
  description = "Microsoft Entra authority host (change for sovereign clouds)"
  type        = string
  default     = "https://login.microsoftonline.com"
}

variable "entra_api_client_id" {
  description = "Client ID of the ContentFlow API app registration"
  type        = string
  validation {
    condition     = var.entra_api_client_id != ""
    error_message = "entra_api_client_id is required (the preprovision hook sets ENTRA_API_CLIENT_ID)."
  }
}

variable "entra_web_client_id" {
  description = "Client ID of the ContentFlow web single-page app registration"
  type        = string
  default     = ""
}

variable "auth_allowed_client_app_ids" {
  description = "Additional client application IDs approved to call the API, comma-separated"
  type        = string
  default     = ""
}

variable "api_additional_cors_origins" {
  description = "Additional browser origins allowed to call the API, comma-separated (the web app origin is always allowed)"
  type        = string
  default     = ""
}

variable "pipeline_approval_required" {
  description = "Require an approved pipeline revision before execution"
  type        = bool
  default     = true
}

variable "pipeline_allow_self_approval" {
  description = "Allow the author of a pipeline revision to approve it (disables separation of duties)"
  type        = bool
  default     = false
}

variable "pipeline_authoring_enabled" {
  description = "Allow pipeline authoring (create, update, approve, delete) through the API"
  type        = bool
  default     = true
}

variable "enable_container_apps_auth" {
  description = "Container Apps authentication: Entra ID token validation for the API and sign-in for the web app"
  type        = bool
  default     = true
}

variable "rate_limit_per_minute" {
  description = "Requests per minute allowed per authenticated caller on the API (0 disables the limit)"
  type        = number
  default     = 300
}

variable "upload_max_file_bytes" {
  description = "Maximum size in bytes of each file uploaded through the API"
  type        = number
  default     = 104857600
}

variable "upload_max_files" {
  description = "Maximum number of files per upload request"
  type        = number
  default     = 20
}

variable "key_vault_enable_purge_protection" {
  description = "Enable Key Vault purge protection"
  type        = bool
  default     = true
}

# ========== AVAILABILITY, SCALE AND RETENTION ==========
variable "enable_zone_redundancy" {
  description = "Zone redundancy for the Container Apps environment, Cosmos DB, Storage and the registry. Set before the first deployment."
  type        = bool
  default     = false
}

variable "cosmos_zone_redundant" {
  description = "Cosmos DB zone redundancy override: empty follows enable_zone_redundancy"
  type        = string
  default     = ""
  validation {
    condition     = contains(["", "true", "false"], var.cosmos_zone_redundant)
    error_message = "cosmos_zone_redundant must be empty, true or false."
  }
}

variable "zone_redundant_min_replicas" {
  description = "Minimum replicas of each app when zone redundancy is enabled (one per zone)"
  type        = number
  default     = 3
}

variable "worker_max_replicas" {
  description = "Maximum worker replicas; the worker scales out with the length of the vault task queue"
  type        = number
  default     = 5
}

variable "worker_queue_length_per_replica" {
  description = "Queued vault tasks per worker replica before the worker scales out"
  type        = number
  default     = 20
}

variable "execution_retention_days" {
  description = "Days to retain execution records and result artifacts (0 keeps them indefinitely)"
  type        = number
  default     = 90
}

variable "alert_email" {
  description = "Email address that receives operational alerts (optional)"
  type        = string
  default     = ""
}
