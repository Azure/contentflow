# ========== NETWORK ==========
# Workload virtual network: private mode, and basic mode with zone redundancy (the Container Apps environment
# stays external in basic mode). Hub: created (Bastion + jumpbox) or an existing Azure Landing Zone hub.

module "network" {
  count                           = local.needs_vnet ? 1 : 0
  source                          = "./modules/network"
  location                        = var.location
  resource_group_name             = azurerm_resource_group.main.name
  tags                            = local.tags
  vnet_name                       = local.names.vnet
  address_prefix                  = var.vnet_address_prefix
  dns_servers                     = [for server in split(",", var.vnet_dns_servers) : trimspace(server) if trimspace(server) != ""]
  existing_vnet_id                = var.existing_vnet_resource_id
  create_subnets_in_existing_vnet = var.create_subnets_in_existing_vnet
  container_apps_subnet_name      = var.container_apps_subnet_name
  container_apps_subnet_prefix    = var.container_apps_subnet_prefix
  create_private_endpoint_subnet  = local.is_private
  private_endpoint_subnet_name    = var.private_endpoint_subnet_name
  private_endpoint_subnet_prefix  = var.private_endpoint_subnet_prefix
  egress_next_hop_ip              = local.is_private ? var.hub_firewall_private_ip : ""
}

module "hub" {
  count                  = local.create_hub ? 1 : 0
  source                 = "./modules/hub"
  location               = var.location
  resource_group_name    = azurerm_resource_group.main.name
  tags                   = local.tags
  name_prefix            = local.resource_token
  vnet_name              = local.names.hub_vnet
  address_prefix         = var.hub_vnet_address_prefix
  deploy_bastion         = var.deploy_bastion
  bastion_subnet_prefix  = var.hub_bastion_subnet_prefix
  deploy_jumpbox         = var.deploy_jumpbox
  jumpbox_subnet_prefix  = var.hub_jumpbox_subnet_prefix
  jumpbox_vm_name        = local.names.jumpbox
  jumpbox_vm_size        = var.jumpbox_vm_size
  jumpbox_admin_username = var.jumpbox_admin_username
  jumpbox_admin_password = var.jumpbox_admin_password
}

locals {
  vnet_id                    = local.needs_vnet ? module.network[0].vnet_id : ""
  vnet_name                  = local.needs_vnet ? module.network[0].vnet_name : ""
  container_apps_subnet_id   = local.needs_vnet ? module.network[0].container_apps_subnet_id : ""
  private_endpoint_subnet_id = local.is_private ? module.network[0].private_endpoint_subnet_id : ""

  hub_vnet_id   = local.use_existing_hub ? var.existing_hub_vnet_resource_id : (local.create_hub ? module.hub[0].vnet_id : "")
  hub_vnet_name = local.use_existing_hub ? split("/", var.existing_hub_vnet_resource_id)[8] : (local.create_hub ? module.hub[0].vnet_name : "")
}

# ---------- Peering (azapi: an existing hub can be in another subscription) ----------
# Hub side first: a workload peering that uses the hub gateway needs the hub to allow gateway transit
resource "azapi_resource" "hub_to_workload_peering" {
  count     = local.configure_hub ? 1 : 0
  type      = "Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01"
  name      = "peer-${local.vnet_name}"
  parent_id = local.hub_vnet_id
  body = {
    properties = {
      remoteVirtualNetwork      = { id = local.vnet_id }
      allowVirtualNetworkAccess = true
      allowForwardedTraffic     = true
      allowGatewayTransit       = local.use_existing_hub && var.use_hub_gateway
      useRemoteGateways         = false
    }
  }
  depends_on = [module.network, module.hub]
}

resource "azapi_resource" "workload_to_hub_peering" {
  count     = local.is_private && var.hub_mode != "none" ? 1 : 0
  type      = "Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01"
  name      = "peer-${local.hub_vnet_name}"
  parent_id = local.vnet_id
  body = {
    properties = {
      remoteVirtualNetwork      = { id = local.hub_vnet_id }
      allowVirtualNetworkAccess = true
      allowForwardedTraffic     = true
      allowGatewayTransit       = false
      useRemoteGateways         = local.use_existing_hub && var.use_hub_gateway
    }
  }
  depends_on = [module.network, module.hub, azapi_resource.hub_to_workload_peering]
}

# ---------- Private DNS (private mode) ----------
locals {
  # Public cloud zone names
  private_dns_zone_names = {
    blob               = "privatelink.blob.core.windows.net"
    queue              = "privatelink.queue.core.windows.net"
    cosmos             = "privatelink.documents.azure.com"
    app_config         = "privatelink.azconfig.io"
    key_vault          = "privatelink.vaultcore.azure.net"
    container_registry = "privatelink.azurecr.io"
    cognitive_services = "privatelink.cognitiveservices.azure.com"
    openai             = "privatelink.openai.azure.com"
    ai_services        = "privatelink.services.ai.azure.com"
  }
  reuse_private_dns_zones = local.is_private && var.existing_private_dns_zones_resource_group_id != ""

  workload_vnet_link = { workload = { id = local.vnet_id, name = local.vnet_name } }
  hub_vnet_link      = local.configure_hub ? { hub = { id = local.hub_vnet_id, name = local.hub_vnet_name } } : {}
  # Created zones: link the workload and hub networks. Existing (landing zone) zones: link the workload network only.
  private_dns_linked_vnets = local.reuse_private_dns_zones ? (
    var.link_vnet_to_existing_private_dns_zones ? local.workload_vnet_link : {}
  ) : merge(local.workload_vnet_link, local.hub_vnet_link)
}

module "private_dns" {
  count                   = local.is_private ? 1 : 0
  source                  = "./modules/private-dns"
  resource_group_name     = azurerm_resource_group.main.name
  tags                    = local.tags
  zone_names              = local.private_dns_zone_names
  create_zones            = !local.reuse_private_dns_zones
  zones_resource_group_id = var.existing_private_dns_zones_resource_group_id
  linked_vnets            = local.private_dns_linked_vnets
}

# ---------- Private endpoints (private mode; AI Foundry's endpoint is in its module) ----------
locals {
  private_endpoints = local.is_private ? {
    "${local.names.storage}-blob"  = { resource_id = module.storage.id, group = "blob", zone = "blob" }
    "${local.names.storage}-queue" = { resource_id = module.storage.id, group = "queue", zone = "queue" }
    (local.names.cosmos)           = { resource_id = module.cosmos.id, group = "Sql", zone = "cosmos" }
    (local.names.app_config)       = { resource_id = module.app_config.id, group = "configurationStores", zone = "app_config" }
    (local.names.key_vault)        = { resource_id = module.key_vault.id, group = "vault", zone = "key_vault" }
    (local.names.registry)         = { resource_id = module.container_registry.id, group = "registry", zone = "container_registry" }
  } : {}
}

resource "azurerm_private_endpoint" "this" {
  for_each                      = local.private_endpoints
  name                          = "pe-${each.key}"
  location                      = var.location
  resource_group_name           = azurerm_resource_group.main.name
  subnet_id                     = local.private_endpoint_subnet_id
  custom_network_interface_name = "pe-${each.key}-nic"
  tags                          = local.tags

  private_service_connection {
    name                           = "pe-${each.key}"
    private_connection_resource_id = each.value.resource_id
    subresource_names              = [each.value.group]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "default"
    private_dns_zone_ids = [module.private_dns[0].zone_ids[each.value.zone]]
  }
}
