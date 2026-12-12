# Container Registry for the ContentFlow images (built by azd with ACR Tasks). Entra ID authentication only.

variable "name" { type = string }
variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }
variable "sku" { type = string }
variable "zone_redundant" { type = bool }

variable "public_network_access_enabled" {
  description = "Keep the public endpoint (Entra-only) so azd remote builds can push; false makes the registry fully private"
  type        = bool
}

variable "allow_tasks_network_bypass" { type = bool }

variable "pull_principal_ids" {
  description = "Principals granted AcrPull, keyed by a static name"
  type        = map(string)
}

locals {
  # Private endpoints and zone redundancy need Premium
  sku        = !var.public_network_access_enabled || var.zone_redundant ? "Premium" : var.sku
  is_premium = local.sku == "Premium"
}

resource "azurerm_container_registry" "this" {
  name                                         = var.name
  location                                     = var.location
  resource_group_name                          = var.resource_group_name
  sku                                          = local.sku
  admin_enabled                                = false
  anonymous_pull_enabled                       = false
  data_endpoint_enabled                        = false
  public_network_access_enabled                = var.public_network_access_enabled
  network_rule_bypass_option                   = "AzureServices"
  network_rule_bypass_for_tasks_enabled        = var.allow_tasks_network_bypass
  zone_redundancy_enabled                      = var.zone_redundant
  azuread_authentication_as_arm_policy_enabled = true
  tags                                         = var.tags

  dynamic "network_rule_set" {
    for_each = local.is_premium ? [1] : []
    content {
      default_action = var.public_network_access_enabled ? "Allow" : "Deny"
    }
  }
}

resource "azurerm_role_assignment" "acr_pull" {
  for_each             = var.pull_principal_ids
  scope                = azurerm_container_registry.this.id
  role_definition_name = "AcrPull"
  principal_id         = each.value
  principal_type       = "ServicePrincipal"
}

output "id" {
  value = azurerm_container_registry.this.id
}

output "name" {
  value = azurerm_container_registry.this.name
}

output "login_server" {
  value = azurerm_container_registry.this.login_server
}
