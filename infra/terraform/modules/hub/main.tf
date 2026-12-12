# Hub virtual network created for a private deployment when no Azure Landing Zone hub is reused.
# Optional Azure Bastion and a Windows jumpbox let operators reach the internal web app and API.

variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }
variable "name_prefix" { type = string }
variable "vnet_name" { type = string }
variable "address_prefix" { type = string }
variable "deploy_bastion" { type = bool }
variable "bastion_subnet_prefix" { type = string }
variable "deploy_jumpbox" { type = bool }
variable "jumpbox_subnet_prefix" { type = string }
variable "jumpbox_vm_name" { type = string }
variable "jumpbox_vm_size" { type = string }
variable "jumpbox_admin_username" { type = string }

variable "jumpbox_admin_password" {
  type      = string
  sensitive = true
}

resource "azurerm_virtual_network" "hub" {
  name                = var.vnet_name
  location            = var.location
  resource_group_name = var.resource_group_name
  address_space       = [var.address_prefix]
  tags                = var.tags
}

# ---------- Azure Bastion ----------
resource "azurerm_subnet" "bastion" {
  count                = var.deploy_bastion ? 1 : 0
  name                 = "AzureBastionSubnet"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.hub.name
  address_prefixes     = [var.bastion_subnet_prefix]
}

resource "azurerm_public_ip" "bastion" {
  count               = var.deploy_bastion ? 1 : 0
  name                = "pip-bas-${var.name_prefix}"
  location            = var.location
  resource_group_name = var.resource_group_name
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = var.tags
}

resource "azurerm_bastion_host" "this" {
  count               = var.deploy_bastion ? 1 : 0
  name                = "bas-${var.name_prefix}"
  location            = var.location
  resource_group_name = var.resource_group_name
  sku                 = "Basic"
  tags                = var.tags

  ip_configuration {
    name                 = "ipconfig"
    subnet_id            = azurerm_subnet.bastion[0].id
    public_ip_address_id = azurerm_public_ip.bastion[0].id
  }
}

# ---------- Jumpbox: no public IP; outbound internet (Entra sign-in, browser, updates) through a NAT gateway ----------
resource "azurerm_subnet" "jumpbox" {
  count                           = var.deploy_jumpbox ? 1 : 0
  name                            = "snet-jumpbox"
  resource_group_name             = var.resource_group_name
  virtual_network_name            = azurerm_virtual_network.hub.name
  address_prefixes                = [var.jumpbox_subnet_prefix]
  default_outbound_access_enabled = false

  depends_on = [azurerm_subnet.bastion]
}

resource "azurerm_network_security_group" "jumpbox" {
  count               = var.deploy_jumpbox ? 1 : 0
  name                = "nsg-${var.vnet_name}-snet-jumpbox"
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = var.tags

  dynamic "security_rule" {
    for_each = var.deploy_bastion ? [1] : []
    content {
      name                       = "allow-rdp-from-bastion"
      priority                   = 100
      direction                  = "Inbound"
      access                     = "Allow"
      protocol                   = "Tcp"
      source_address_prefix      = var.bastion_subnet_prefix
      source_port_range          = "*"
      destination_address_prefix = "*"
      destination_port_range     = "3389"
    }
  }
}

resource "azurerm_subnet_network_security_group_association" "jumpbox" {
  count                     = var.deploy_jumpbox ? 1 : 0
  subnet_id                 = azurerm_subnet.jumpbox[0].id
  network_security_group_id = azurerm_network_security_group.jumpbox[0].id
}

resource "azurerm_public_ip" "nat" {
  count               = var.deploy_jumpbox ? 1 : 0
  name                = "pip-nat-${var.name_prefix}"
  location            = var.location
  resource_group_name = var.resource_group_name
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = var.tags
}

resource "azurerm_nat_gateway" "this" {
  count                   = var.deploy_jumpbox ? 1 : 0
  name                    = "nat-${var.name_prefix}"
  location                = var.location
  resource_group_name     = var.resource_group_name
  sku_name                = "Standard"
  idle_timeout_in_minutes = 4
  tags                    = var.tags
}

resource "azurerm_nat_gateway_public_ip_association" "this" {
  count                = var.deploy_jumpbox ? 1 : 0
  nat_gateway_id       = azurerm_nat_gateway.this[0].id
  public_ip_address_id = azurerm_public_ip.nat[0].id
}

resource "azurerm_subnet_nat_gateway_association" "jumpbox" {
  count          = var.deploy_jumpbox ? 1 : 0
  subnet_id      = azurerm_subnet.jumpbox[0].id
  nat_gateway_id = azurerm_nat_gateway.this[0].id
}

resource "azurerm_network_interface" "jumpbox" {
  count               = var.deploy_jumpbox ? 1 : 0
  name                = "nic-${var.jumpbox_vm_name}"
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = var.tags

  ip_configuration {
    name                          = "ipconfig"
    subnet_id                     = azurerm_subnet.jumpbox[0].id
    private_ip_address_allocation = "Dynamic"
  }
}

resource "azurerm_windows_virtual_machine" "jumpbox" {
  count                 = var.deploy_jumpbox ? 1 : 0
  name                  = var.jumpbox_vm_name
  computer_name         = substr(var.jumpbox_vm_name, 0, 15)
  location              = var.location
  resource_group_name   = var.resource_group_name
  size                  = var.jumpbox_vm_size
  admin_username        = var.jumpbox_admin_username
  admin_password        = var.jumpbox_admin_password
  network_interface_ids = [azurerm_network_interface.jumpbox[0].id]
  patch_mode            = "AutomaticByOS"
  # Trusted launch
  secure_boot_enabled = true
  vtpm_enabled        = true
  tags                = var.tags

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "StandardSSD_LRS"
  }

  source_image_reference {
    publisher = "MicrosoftWindowsServer"
    offer     = "WindowsServer"
    sku       = "2025-datacenter-g2"
    version   = "latest"
  }

  # Managed boot diagnostics storage
  boot_diagnostics {}

  lifecycle {
    precondition {
      condition     = var.jumpbox_admin_password != ""
      error_message = "jumpbox_admin_password is required to deploy the jumpbox (azd: the preprovision hook sets JUMPBOX_ADMIN_PASSWORD)."
    }
  }

  depends_on = [azurerm_subnet_nat_gateway_association.jumpbox]
}

output "vnet_id" {
  value = azurerm_virtual_network.hub.id
}

output "vnet_name" {
  value = azurerm_virtual_network.hub.name
}

output "bastion_name" {
  value = var.deploy_bastion ? azurerm_bastion_host.this[0].name : ""
}

output "jumpbox_vm_name" {
  value = var.deploy_jumpbox ? azurerm_windows_virtual_machine.jumpbox[0].name : ""
}
