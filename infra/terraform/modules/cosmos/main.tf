# Cosmos DB (serverless, NoSQL) for pipelines, executions, vaults and the executor catalog.
# Local (key) authentication is disabled: the workload identity uses the built-in data contributor role.

variable "name" { type = string }
variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }
variable "database_name" { type = string }
variable "zone_redundant" { type = bool }
variable "public_network_access_enabled" { type = bool }

variable "containers" {
  description = "Containers by name: partition key path and default TTL in seconds (null: no TTL, -1: per-item TTL)"
  type        = map(object({ partition_key = string, default_ttl = optional(number) }))
}

variable "data_contributor_principal_ids" {
  description = "Principals granted Cosmos DB Built-in Data Contributor, keyed by a static name"
  type        = map(string)
}

resource "azurerm_cosmosdb_account" "this" {
  name                                  = var.name
  location                              = var.location
  resource_group_name                   = var.resource_group_name
  offer_type                            = "Standard"
  kind                                  = "GlobalDocumentDB"
  local_authentication_enabled          = false
  automatic_failover_enabled            = false
  multiple_write_locations_enabled      = false
  free_tier_enabled                     = false
  public_network_access_enabled         = var.public_network_access_enabled
  network_acl_bypass_for_azure_services = true
  tags                                  = var.tags

  capabilities {
    name = "EnableServerless"
  }

  consistency_policy {
    consistency_level = "Session"
  }

  geo_location {
    location          = var.location
    failover_priority = 0
    zone_redundant    = var.zone_redundant
  }

  backup {
    type = "Continuous"
    tier = "Continuous7Days"
  }
}

resource "azurerm_cosmosdb_sql_database" "this" {
  name                = var.database_name
  resource_group_name = var.resource_group_name
  account_name        = azurerm_cosmosdb_account.this.name
}

resource "azurerm_cosmosdb_sql_container" "this" {
  for_each            = var.containers
  name                = each.key
  resource_group_name = var.resource_group_name
  account_name        = azurerm_cosmosdb_account.this.name
  database_name       = azurerm_cosmosdb_sql_database.this.name
  partition_key_paths = [each.value.partition_key]
  default_ttl         = each.value.default_ttl
}

resource "azurerm_cosmosdb_sql_role_assignment" "data_contributor" {
  for_each            = var.data_contributor_principal_ids
  resource_group_name = var.resource_group_name
  account_name        = azurerm_cosmosdb_account.this.name
  # Cosmos DB Built-in Data Contributor
  role_definition_id = "${azurerm_cosmosdb_account.this.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002"
  principal_id       = each.value
  scope              = azurerm_cosmosdb_account.this.id
}

output "id" {
  value = azurerm_cosmosdb_account.this.id
}

output "endpoint" {
  value = azurerm_cosmosdb_account.this.endpoint
}
