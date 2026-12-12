# Log Analytics workspace, Application Insights and operational alerts.
# Existing workspace and Application Insights components can be reused instead of creating new ones.

terraform {
  required_providers {
    azapi = { source = "Azure/azapi" }
  }
}

variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }
variable "log_analytics_workspace_name" { type = string }
variable "app_insights_name" { type = string }
variable "existing_log_analytics_workspace_id" { type = string }
variable "existing_app_insights_id" { type = string }

variable "metrics_publisher_principal_id" {
  description = "Identity that publishes telemetry (Monitoring Metrics Publisher on Application Insights)"
  type        = string
}

variable "alert_name_prefix" { type = string }
variable "alert_email" { type = string }

resource "azurerm_log_analytics_workspace" "this" {
  count               = var.existing_log_analytics_workspace_id == "" ? 1 : 0
  name                = var.log_analytics_workspace_name
  location            = var.location
  resource_group_name = var.resource_group_name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = var.tags
}

locals {
  workspace_id = var.existing_log_analytics_workspace_id != "" ? var.existing_log_analytics_workspace_id : azurerm_log_analytics_workspace.this[0].id
}

resource "azurerm_application_insights" "this" {
  count               = var.existing_app_insights_id == "" ? 1 : 0
  name                = var.app_insights_name
  location            = var.location
  resource_group_name = var.resource_group_name
  workspace_id        = local.workspace_id
  application_type    = "web"
  tags                = var.tags
}

resource "azurerm_role_assignment" "metrics_publisher" {
  count                = var.existing_app_insights_id == "" ? 1 : 0
  scope                = azurerm_application_insights.this[0].id
  role_definition_name = "Monitoring Metrics Publisher"
  principal_id         = var.metrics_publisher_principal_id
  principal_type       = "ServicePrincipal"
}

# An existing component can be in any subscription
data "azapi_resource" "existing_app_insights" {
  count                  = var.existing_app_insights_id != "" ? 1 : 0
  type                   = "Microsoft.Insights/components@2020-02-02"
  resource_id            = var.existing_app_insights_id
  response_export_values = ["properties.ConnectionString"]
}

# ---------- Alerts (queries use the audit events written by the API) ----------
locals {
  alert_rules = {
    "execution-failures" = {
      description = "ContentFlow executions failed or were abandoned after their maximum attempts."
      severity    = 2
      threshold   = 0
      query       = "AppTraces | where tostring(Properties.audit_action) in (\"execution.failed\", \"execution.abandoned\") | summarize Count = count()"
    }
    "execution-recoveries" = {
      description = "Executions were recovered from an expired lease (replica terminated during work)."
      severity    = 3
      threshold   = 0
      query       = "AppTraces | where tostring(Properties.audit_action) == \"execution.recovered\" | summarize Count = count()"
    }
    "api-server-errors" = {
      description = "The ContentFlow API returned server errors."
      severity    = 2
      threshold   = 5
      query       = "AppRequests | where ResultCode startswith \"5\" | summarize Count = count()"
    }
    "authentication-failures" = {
      description = "Spike in rejected tokens or authorization denials."
      severity    = 2
      threshold   = 50
      query       = "AppTraces | where tostring(Properties.audit_action) in (\"authentication.failed\", \"authorization.denied\") | summarize Count = count()"
    }
  }
}

resource "azurerm_monitor_action_group" "ops" {
  count               = var.alert_email != "" ? 1 : 0
  name                = "${var.alert_name_prefix}-ops"
  resource_group_name = var.resource_group_name
  short_name          = "cfops"
  tags                = var.tags

  email_receiver {
    name                    = "operations"
    email_address           = var.alert_email
    use_common_alert_schema = true
  }
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "this" {
  for_each             = local.alert_rules
  name                 = "${var.alert_name_prefix}-${each.key}"
  display_name         = "${var.alert_name_prefix} ${each.key}"
  description          = each.value.description
  location             = var.location
  resource_group_name  = var.resource_group_name
  scopes               = [local.workspace_id]
  severity             = each.value.severity
  evaluation_frequency = "PT15M"
  window_duration      = "PT15M"
  # The tables only exist once the API has sent telemetry
  skip_query_validation   = true
  auto_mitigation_enabled = true
  tags                    = var.tags

  criteria {
    query                   = each.value.query
    time_aggregation_method = "Total"
    metric_measure_column   = "Count"
    operator                = "GreaterThan"
    threshold               = each.value.threshold

    failing_periods {
      number_of_evaluation_periods             = 1
      minimum_failing_periods_to_trigger_alert = 1
    }
  }

  dynamic "action" {
    for_each = var.alert_email != "" ? [1] : []
    content {
      action_groups = [azurerm_monitor_action_group.ops[0].id]
    }
  }
}

output "workspace_id" {
  value = local.workspace_id
}

# The connection string identifies the component for telemetry ingestion; it's passed to the apps as configuration
output "app_insights_connection_string" {
  value = var.existing_app_insights_id != "" ? data.azapi_resource.existing_app_insights[0].output.properties.ConnectionString : nonsensitive(azurerm_application_insights.this[0].connection_string)
}
