# App Configuration store. Basic mode also writes the workload settings as keys
# (contentflow.<common|api|worker>.<NAME>) so operators can override them without a new revision. In private mode
# the store isn't reachable from outside the network, so no keys are written and the apps use their environment.

terraform {
  required_providers {
    time = { source = "hashicorp/time" }
  }
}

variable "name" { type = string }
variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }
variable "public_network_access_enabled" { type = bool }

variable "data_reader_principal_ids" {
  description = "Principals that read configuration (App Configuration Data Reader), keyed by a static name"
  type        = map(string)
}

variable "data_owner_principal_id" {
  description = "Principal that writes the keys (App Configuration Data Owner), usually the deploying user"
  type        = string
}

variable "key_values" {
  description = "Keys to write (empty in private mode)"
  type        = map(string)
}

resource "azurerm_app_configuration" "this" {
  name                       = var.name
  location                   = var.location
  resource_group_name        = var.resource_group_name
  sku                        = "standard"
  local_auth_enabled         = true
  purge_protection_enabled   = false
  soft_delete_retention_days = 1
  public_network_access      = var.public_network_access_enabled ? "Enabled" : "Disabled"
  # Azure Resource Manager calls the data plane with the caller's identity
  data_plane_proxy_authentication_mode             = "Pass-through"
  data_plane_proxy_private_link_delegation_enabled = !var.public_network_access_enabled
  tags                                             = var.tags
}

resource "azurerm_role_assignment" "data_reader" {
  for_each             = var.data_reader_principal_ids
  scope                = azurerm_app_configuration.this.id
  role_definition_name = "App Configuration Data Reader"
  principal_id         = each.value
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "data_owner" {
  scope                = azurerm_app_configuration.this.id
  role_definition_name = "App Configuration Data Owner"
  principal_id         = var.data_owner_principal_id
}

# A new role assignment takes a short while to apply to the data plane
resource "time_sleep" "data_owner_propagation" {
  count           = length(var.key_values) > 0 ? 1 : 0
  create_duration = "60s"
  depends_on      = [azurerm_role_assignment.data_owner]
}

resource "azurerm_app_configuration_key" "this" {
  for_each               = var.key_values
  configuration_store_id = azurerm_app_configuration.this.id
  key                    = each.key
  value                  = each.value
  content_type           = "text/plain"
  depends_on             = [time_sleep.data_owner_propagation]
}

output "id" {
  value = azurerm_app_configuration.this.id
}

output "name" {
  value = azurerm_app_configuration.this.name
}

output "endpoint" {
  value = azurerm_app_configuration.this.endpoint
}
