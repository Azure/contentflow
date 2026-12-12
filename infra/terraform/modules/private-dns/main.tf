# Private DNS zones for the private endpoints.
# - create_zones = true: creates the zones in this deployment's resource group and links them to the virtual networks
# - create_zones = false: reuses existing zones (for example a landing zone's central zones, possibly in another
#   subscription) and only adds the virtual network links

terraform {
  required_providers {
    azapi = { source = "Azure/azapi" }
  }
}

variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }

variable "zone_names" {
  description = "Private DNS zone name per endpoint type, e.g. { blob = \"privatelink.blob.core.windows.net\" }"
  type        = map(string)
}

variable "create_zones" { type = bool }

variable "zones_resource_group_id" {
  description = "Resource group ID of the existing zones (create_zones = false)"
  type        = string
}

variable "linked_vnets" {
  description = "Virtual networks to link, keyed by a static name (for example workload, hub)"
  type        = map(object({ id = string, name = string }))
}

locals {
  links = {
    for pair in setproduct(keys(var.zone_names), keys(var.linked_vnets)) : "${pair[0]}.${pair[1]}" => {
      zone = pair[0]
      vnet = var.linked_vnets[pair[1]]
    }
  }
}

resource "azurerm_private_dns_zone" "this" {
  for_each            = var.create_zones ? var.zone_names : {}
  name                = each.value
  resource_group_name = var.resource_group_name
  tags                = var.tags
}

resource "azurerm_private_dns_zone_virtual_network_link" "this" {
  for_each             = var.create_zones ? local.links : {}
  name                 = "link-${each.value.vnet.name}"
  private_dns_zone_id  = azurerm_private_dns_zone.this[each.value.zone].id
  virtual_network_id   = each.value.vnet.id
  registration_enabled = false
  tags                 = var.tags
}

# Links to existing zones (any subscription)
resource "azapi_resource" "existing_zone_link" {
  for_each  = var.create_zones ? {} : local.links
  type      = "Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01"
  name      = "link-${each.value.vnet.name}"
  parent_id = "${var.zones_resource_group_id}/providers/Microsoft.Network/privateDnsZones/${var.zone_names[each.value.zone]}"
  location  = "global"
  tags      = var.tags
  body = {
    properties = {
      registrationEnabled = false
      virtualNetwork      = { id = each.value.vnet.id }
    }
  }
}

output "zone_ids" {
  value = {
    for key, name in var.zone_names : key => (
      var.create_zones ? azurerm_private_dns_zone.this[key].id : "${var.zones_resource_group_id}/providers/Microsoft.Network/privateDnsZones/${name}"
    )
  }
}
