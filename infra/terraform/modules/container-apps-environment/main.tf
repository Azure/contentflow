# Container Apps environment (workload profiles, Consumption). Private mode: internal environment in the workload
# virtual network, with a private DNS zone that resolves <default domain> and *.<default domain> to its internal IP.
# Basic mode: external; integrated with a virtual network only for zone redundancy.

variable "name" { type = string }
variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }
variable "identity_id" { type = string }
variable "log_analytics_workspace_id" { type = string }

variable "vnet_integrated" {
  description = "Deploy the environment into infrastructure_subnet_id"
  type        = bool
}

variable "infrastructure_subnet_id" {
  description = "Infrastructure subnet (vnet_integrated)"
  type        = string
}

variable "internal" { type = bool }
variable "zone_redundant" { type = bool }

variable "private_dns_linked_vnets" {
  description = "Virtual networks linked to the environment's private DNS zone (internal environments), keyed by a static name"
  type        = map(string)
}

resource "azurerm_container_app_environment" "this" {
  name                           = var.name
  location                       = var.location
  resource_group_name            = var.resource_group_name
  infrastructure_subnet_id       = var.vnet_integrated ? var.infrastructure_subnet_id : null
  internal_load_balancer_enabled = var.vnet_integrated ? var.internal : null
  zone_redundancy_enabled        = var.vnet_integrated ? var.zone_redundant : null
  public_network_access          = var.internal ? "Disabled" : "Enabled"
  # Logs go through Azure Monitor diagnostic settings (Entra-authenticated) instead of the workspace shared key
  logs_destination = "azure-monitor"
  tags             = var.tags

  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }

  identity {
    type         = "SystemAssigned, UserAssigned"
    identity_ids = [var.identity_id]
  }
}

# Console and system logs of the apps (ContainerAppConsoleLogs / ContainerAppSystemLogs tables)
resource "azurerm_monitor_diagnostic_setting" "logs" {
  name                       = "container-apps-logs"
  target_resource_id         = azurerm_container_app_environment.this.id
  log_analytics_workspace_id = var.log_analytics_workspace_id

  enabled_log {
    category_group = "allLogs"
  }

  enabled_metric {
    category = "AllMetrics"
  }
}

# ---------- Private DNS for an internal environment ----------
resource "azurerm_private_dns_zone" "environment" {
  count               = var.internal ? 1 : 0
  name                = azurerm_container_app_environment.this.default_domain
  resource_group_name = var.resource_group_name
  tags                = var.tags
}

resource "azurerm_private_dns_a_record" "wildcard" {
  count               = var.internal ? 1 : 0
  name                = "*"
  private_dns_zone_id = azurerm_private_dns_zone.environment[0].id
  ttl                 = 300
  records             = [azurerm_container_app_environment.this.static_ip_address]
}

resource "azurerm_private_dns_a_record" "apex" {
  count               = var.internal ? 1 : 0
  name                = "@"
  private_dns_zone_id = azurerm_private_dns_zone.environment[0].id
  ttl                 = 300
  records             = [azurerm_container_app_environment.this.static_ip_address]
}

resource "azurerm_private_dns_zone_virtual_network_link" "environment" {
  for_each             = var.internal ? var.private_dns_linked_vnets : {}
  name                 = "link-${each.key}"
  private_dns_zone_id  = azurerm_private_dns_zone.environment[0].id
  virtual_network_id   = each.value
  registration_enabled = false
  tags                 = var.tags
}

output "id" {
  value = azurerm_container_app_environment.this.id
}

output "default_domain" {
  value = azurerm_container_app_environment.this.default_domain
}

output "static_ip" {
  value = azurerm_container_app_environment.this.static_ip_address
}
