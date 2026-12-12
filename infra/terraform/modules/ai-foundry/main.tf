# Azure AI Foundry account (AIServices) with a project and the model deployments used by the AI executors and
# Azure Content Understanding. Key authentication is disabled; the workload identity has the Azure AI User role.

variable "name" { type = string }
variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }
variable "public_network_access_enabled" { type = bool }

variable "model_deployments" {
  description = "Model deployments: chat, cu_completion (skipped when it shares the chat deployment) and cu_embedding"
  type = object({
    chat          = object({ name = string, model = string, version = string, sku = string, capacity = number })
    cu_completion = object({ name = string, model = string, version = string, sku = string, capacity = number })
    cu_embedding  = object({ name = string, model = string, version = string, sku = string, capacity = number })
  })
}

variable "ai_user_principal_ids" {
  description = "Principals granted Azure AI User (Foundry User), keyed by a static name"
  type        = map(string)
}

variable "create_private_endpoint" { type = bool }

variable "private_endpoint_subnet_id" {
  description = "Subnet for the account's private endpoint (create_private_endpoint)"
  type        = string
}

variable "private_dns_zone_ids" {
  description = "Zone IDs for the private endpoint: cognitiveServices, openAi and aiServices"
  type        = list(string)
}

resource "azurerm_cognitive_account" "this" {
  name                          = var.name
  location                      = var.location
  resource_group_name           = var.resource_group_name
  kind                          = "AIServices"
  sku_name                      = "S0"
  custom_subdomain_name         = var.name
  local_auth_enabled            = false
  project_management_enabled    = true
  public_network_access_enabled = var.public_network_access_enabled
  tags                          = var.tags

  identity {
    type = "SystemAssigned"
  }

  network_acls {
    default_action = var.public_network_access_enabled ? "Allow" : "Deny"
    bypass         = "AzureServices"
  }
}

resource "azurerm_cognitive_account_project" "this" {
  name                 = "contentflow-project"
  cognitive_account_id = azurerm_cognitive_account.this.id
  location             = var.location
  display_name         = "ContentFlow"
  description          = "AI Foundry project for ContentFlow Solution Accelerator"
  tags                 = var.tags

  identity {
    type = "SystemAssigned"
  }
}

# Deployments on one account are created one at a time
resource "azurerm_cognitive_deployment" "chat" {
  name                 = var.model_deployments.chat.name
  cognitive_account_id = azurerm_cognitive_account.this.id

  model {
    format  = "OpenAI"
    name    = var.model_deployments.chat.model
    version = var.model_deployments.chat.version
  }

  sku {
    name     = var.model_deployments.chat.sku
    capacity = var.model_deployments.chat.capacity
  }

  depends_on = [azurerm_cognitive_account_project.this]
}

resource "azurerm_cognitive_deployment" "cu_completion" {
  count                = var.model_deployments.cu_completion.name == var.model_deployments.chat.name ? 0 : 1
  name                 = var.model_deployments.cu_completion.name
  cognitive_account_id = azurerm_cognitive_account.this.id

  model {
    format  = "OpenAI"
    name    = var.model_deployments.cu_completion.model
    version = var.model_deployments.cu_completion.version
  }

  sku {
    name     = var.model_deployments.cu_completion.sku
    capacity = var.model_deployments.cu_completion.capacity
  }

  depends_on = [azurerm_cognitive_deployment.chat]
}

resource "azurerm_cognitive_deployment" "cu_embedding" {
  name                 = var.model_deployments.cu_embedding.name
  cognitive_account_id = azurerm_cognitive_account.this.id

  model {
    format  = "OpenAI"
    name    = var.model_deployments.cu_embedding.model
    version = var.model_deployments.cu_embedding.version
  }

  sku {
    name     = var.model_deployments.cu_embedding.sku
    capacity = var.model_deployments.cu_embedding.capacity
  }

  depends_on = [azurerm_cognitive_deployment.chat, azurerm_cognitive_deployment.cu_completion]
}

data "azurerm_subscription" "current" {}

resource "azurerm_role_assignment" "ai_user" {
  for_each = var.ai_user_principal_ids
  scope    = azurerm_cognitive_account.this.id
  # Azure AI User (displayed as Foundry User); referenced by ID because the display name has changed
  role_definition_id = "${data.azurerm_subscription.current.id}/providers/Microsoft.Authorization/roleDefinitions/53ca6127-db72-4b80-b1b0-d745d6d5456d"
  principal_id       = each.value
  principal_type     = "ServicePrincipal"
}

resource "azurerm_private_endpoint" "this" {
  count                         = var.create_private_endpoint ? 1 : 0
  name                          = "pe-${var.name}"
  location                      = var.location
  resource_group_name           = var.resource_group_name
  subnet_id                     = var.private_endpoint_subnet_id
  custom_network_interface_name = "pe-${var.name}-nic"
  tags                          = var.tags

  private_service_connection {
    name                           = "pe-${var.name}"
    private_connection_resource_id = azurerm_cognitive_account.this.id
    subresource_names              = ["account"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "default"
    private_dns_zone_ids = var.private_dns_zone_ids
  }
}

output "name" {
  value = azurerm_cognitive_account.this.name
}

output "project_name" {
  value = azurerm_cognitive_account_project.this.name
}

output "openai_endpoint" {
  value = "https://${azurerm_cognitive_account.this.custom_subdomain_name}.openai.azure.com/"
}

output "content_understanding_endpoint" {
  value = "https://${azurerm_cognitive_account.this.custom_subdomain_name}.services.ai.azure.com/"
}
