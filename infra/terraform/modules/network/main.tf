# Workload (spoke) virtual network for the Container Apps environment and the private endpoints.
# - Creates a virtual network, or
# - uses an existing one (same subscription), optionally creating the ContentFlow subnets in it.
# Basic mode with zone redundancy only needs the Container Apps subnet.

variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }

variable "vnet_name" {
  description = "Name of the virtual network to create (ignored when existing_vnet_id is set)"
  type        = string
}

variable "address_prefix" { type = string }
variable "dns_servers" { type = list(string) }
variable "existing_vnet_id" { type = string }
variable "create_subnets_in_existing_vnet" { type = bool }
variable "container_apps_subnet_name" { type = string }
variable "container_apps_subnet_prefix" { type = string }
variable "create_private_endpoint_subnet" { type = bool }
variable "private_endpoint_subnet_name" { type = string }
variable "private_endpoint_subnet_prefix" { type = string }

variable "egress_next_hop_ip" {
  description = "Hub firewall IP for a 0.0.0.0/0 route on the Container Apps subnet. Empty: platform egress."
  type        = string
}

locals {
  create_vnet = var.existing_vnet_id == ""
  # Subnets are managed here for a created virtual network, or when asked to add them to an existing one
  manage_subnets = local.create_vnet || var.create_subnets_in_existing_vnet
  # Network security groups and the route table live in the virtual network's resource group
  vnet_resource_group = local.create_vnet ? var.resource_group_name : split("/", var.existing_vnet_id)[4]
  vnet_name           = local.create_vnet ? var.vnet_name : split("/", var.existing_vnet_id)[8]
  vnet_id             = local.create_vnet ? azurerm_virtual_network.this[0].id : var.existing_vnet_id
}

resource "azurerm_virtual_network" "this" {
  count               = local.create_vnet ? 1 : 0
  name                = var.vnet_name
  location            = var.location
  resource_group_name = var.resource_group_name
  address_space       = [var.address_prefix]
  dns_servers         = var.dns_servers
  tags                = var.tags
}

# ---------- Container Apps subnet ----------
resource "azurerm_network_security_group" "container_apps" {
  count               = local.manage_subnets ? 1 : 0
  name                = "nsg-${local.vnet_name}-${var.container_apps_subnet_name}"
  location            = var.location
  resource_group_name = local.vnet_resource_group
  tags                = var.tags
}

resource "azurerm_route_table" "egress" {
  count               = local.manage_subnets && var.egress_next_hop_ip != "" ? 1 : 0
  name                = "rt-${local.vnet_name}-${var.container_apps_subnet_name}"
  location            = var.location
  resource_group_name = local.vnet_resource_group
  tags                = var.tags

  route {
    name                   = "default-via-hub-firewall"
    address_prefix         = "0.0.0.0/0"
    next_hop_type          = "VirtualAppliance"
    next_hop_in_ip_address = var.egress_next_hop_ip
  }
}

resource "azurerm_subnet" "container_apps" {
  count                = local.manage_subnets ? 1 : 0
  name                 = var.container_apps_subnet_name
  resource_group_name  = local.vnet_resource_group
  virtual_network_name = local.vnet_name
  address_prefixes     = [var.container_apps_subnet_prefix]

  delegation {
    name = "Microsoft.App.environments"
    service_delegation {
      name = "Microsoft.App/environments"
      # Azure adds this action to the delegation; declaring it keeps plans free of changes
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }

  depends_on = [azurerm_virtual_network.this]
}

resource "azurerm_subnet_network_security_group_association" "container_apps" {
  count                     = local.manage_subnets ? 1 : 0
  subnet_id                 = azurerm_subnet.container_apps[0].id
  network_security_group_id = azurerm_network_security_group.container_apps[0].id
}

resource "azurerm_subnet_route_table_association" "container_apps" {
  count          = local.manage_subnets && var.egress_next_hop_ip != "" ? 1 : 0
  subnet_id      = azurerm_subnet.container_apps[0].id
  route_table_id = azurerm_route_table.egress[0].id
}

# ---------- Private endpoint subnet ----------
resource "azurerm_network_security_group" "private_endpoints" {
  count               = local.manage_subnets && var.create_private_endpoint_subnet ? 1 : 0
  name                = "nsg-${local.vnet_name}-${var.private_endpoint_subnet_name}"
  location            = var.location
  resource_group_name = local.vnet_resource_group
  tags                = var.tags
}

resource "azurerm_subnet" "private_endpoints" {
  count                             = local.manage_subnets && var.create_private_endpoint_subnet ? 1 : 0
  name                              = var.private_endpoint_subnet_name
  resource_group_name               = local.vnet_resource_group
  virtual_network_name              = local.vnet_name
  address_prefixes                  = [var.private_endpoint_subnet_prefix]
  private_endpoint_network_policies = "Enabled"
  default_outbound_access_enabled   = false

  # Subnets of one virtual network are written one at a time
  depends_on = [azurerm_subnet.container_apps]
}

resource "azurerm_subnet_network_security_group_association" "private_endpoints" {
  count                     = local.manage_subnets && var.create_private_endpoint_subnet ? 1 : 0
  subnet_id                 = azurerm_subnet.private_endpoints[0].id
  network_security_group_id = azurerm_network_security_group.private_endpoints[0].id
}

output "vnet_id" {
  value = local.vnet_id
}

output "vnet_name" {
  value = local.vnet_name
}

output "container_apps_subnet_id" {
  value = local.manage_subnets ? azurerm_subnet.container_apps[0].id : "${var.existing_vnet_id}/subnets/${var.container_apps_subnet_name}"
}

output "private_endpoint_subnet_id" {
  value = !var.create_private_endpoint_subnet ? "" : (
    local.manage_subnets ? azurerm_subnet.private_endpoints[0].id : "${var.existing_vnet_id}/subnets/${var.private_endpoint_subnet_name}"
  )
}
