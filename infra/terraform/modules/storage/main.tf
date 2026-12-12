# Storage account for documents, execution artifacts and the vault task queue.
# Shared keys are disabled: every caller uses Microsoft Entra ID.

variable "name" { type = string }
variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }
variable "zone_redundant" { type = bool }
variable "public_network_access_enabled" { type = bool }
variable "container_name" { type = string }
variable "queue_name" { type = string }
variable "log_analytics_workspace_id" { type = string }

variable "retention_days" {
  description = "Days after which execution artifacts (<container>/<artifacts_prefix>/) are deleted; 0 keeps them"
  type        = number
}

variable "artifacts_prefix" { type = string }

variable "data_contributor_principal_ids" {
  description = "Principals granted Storage Blob Data Contributor and Storage Queue Data Contributor, keyed by a static name"
  type        = map(string)
}

resource "azurerm_storage_account" "this" {
  name                            = var.name
  location                        = var.location
  resource_group_name             = var.resource_group_name
  account_kind                    = "StorageV2"
  account_tier                    = "Standard"
  account_replication_type        = var.zone_redundant ? "ZRS" : "LRS"
  access_tier                     = "Hot"
  shared_access_key_enabled       = false
  default_to_oauth_authentication = true
  allow_nested_items_to_be_public = false
  min_tls_version                 = "TLS1_2"
  public_network_access           = var.public_network_access_enabled ? "Enabled" : "Disabled"
  tags                            = var.tags

  # Private mode denies traffic that doesn't come through the private endpoints (basic mode keeps the default: allow)
  dynamic "network_rules" {
    for_each = var.public_network_access_enabled ? [] : [1]
    content {
      default_action = "Deny"
      bypass         = ["AzureServices"]
    }
  }

  blob_properties {
    delete_retention_policy {
      days = 7
    }
    container_delete_retention_policy {
      days = 7
    }
  }
}

# Containers and queues are created through Azure Resource Manager, so this also works in private mode
resource "azurerm_storage_container" "content" {
  name                  = var.container_name
  storage_account_id    = azurerm_storage_account.this.id
  container_access_type = "private"
}

resource "azurerm_storage_queue" "tasks" {
  name               = var.queue_name
  storage_account_id = azurerm_storage_account.this.id
}

resource "azurerm_storage_management_policy" "retention" {
  count              = var.retention_days > 0 ? 1 : 0
  storage_account_id = azurerm_storage_account.this.id

  rule {
    name    = "expire-execution-artifacts"
    enabled = true
    filters {
      blob_types   = ["blockBlob"]
      prefix_match = ["${var.container_name}/${var.artifacts_prefix}/"]
    }
    actions {
      base_blob {
        delete_after_days_since_modification_greater_than = var.retention_days
      }
    }
  }
}

resource "azurerm_monitor_diagnostic_setting" "this" {
  name                       = "storage-metrics"
  target_resource_id         = azurerm_storage_account.this.id
  log_analytics_workspace_id = var.log_analytics_workspace_id

  enabled_metric {
    category = "Transaction"
  }
}

locals {
  role_assignments = {
    for pair in setproduct(keys(var.data_contributor_principal_ids), ["Storage Blob Data Contributor", "Storage Queue Data Contributor"]) :
    "${pair[0]}-${pair[1]}" => { principal_id = var.data_contributor_principal_ids[pair[0]], role = pair[1] }
  }
}

resource "azurerm_role_assignment" "data_contributor" {
  for_each             = local.role_assignments
  scope                = azurerm_storage_account.this.id
  role_definition_name = each.value.role
  principal_id         = each.value.principal_id
}

output "id" {
  value = azurerm_storage_account.this.id
}

output "name" {
  value = azurerm_storage_account.this.name
}

output "primary_queue_endpoint" {
  value = azurerm_storage_account.this.primary_queue_endpoint
}
