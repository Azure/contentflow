# One Container App (API, worker or web), with optional Container Apps authentication.
# Before azd deploys the first application image, the app runs a placeholder image with no replicas and no health
# probes (the placeholder listens on another port); the next provision applies them (see finalize_deployment.py).

terraform {
  required_providers {
    azapi = { source = "Azure/azapi" }
  }
}

variable "name" { type = string }
variable "location" { type = string }
variable "resource_group_name" { type = string }
variable "tags" { type = map(string) }
variable "environment_id" { type = string }
variable "registry_server" { type = string }

variable "identity_id" {
  description = "User-assigned identity used to pull images (and by the application)"
  type        = string
}

variable "image" {
  description = "Deployed image; empty before the first azd deploy"
  type        = string
}

variable "placeholder_image" {
  type    = string
  default = "mcr.microsoft.com/k8se/quickstart:latest"
}

variable "target_port" { type = number }
variable "external_ingress" { type = bool }

variable "cors_allowed_origins" {
  type    = list(string)
  default = []
}

variable "cpu" { type = number }
variable "memory" { type = string }

variable "startup_probe_path" {
  type    = string
  default = ""
}

variable "liveness_probe_path" {
  type    = string
  default = ""
}

variable "readiness_probe_path" {
  type    = string
  default = ""
}

variable "termination_grace_period_seconds" {
  type    = number
  default = 30
}

variable "min_replicas" { type = number }
variable "max_replicas" { type = number }

variable "queue_scale_rule" {
  description = "Scale on the length of a Storage queue (KEDA azure-queue scaler, authenticated with identity_id)"
  type        = object({ account_name = string, queue_name = string, queue_length = number })
  default     = null
}

variable "env" {
  description = "Environment variables"
  type        = map(string)
}

variable "auth_config" {
  description = "Container Apps authentication settings (authConfigs properties); null disables platform authentication"
  type        = any
  default     = null
}

locals {
  has_image = var.image != ""
  # A plain HTTP concurrency rule when the app can scale and has no queue rule
  http_scaling = var.queue_scale_rule == null && var.max_replicas > var.min_replicas
}

resource "azurerm_container_app" "this" {
  name                         = var.name
  resource_group_name          = var.resource_group_name
  container_app_environment_id = var.environment_id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = var.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [var.identity_id]
  }

  registry {
    server   = var.registry_server
    identity = var.identity_id
  }

  ingress {
    external_enabled           = var.external_ingress
    target_port                = var.target_port
    transport                  = "auto"
    allow_insecure_connections = false

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }

    dynamic "cors" {
      for_each = length(var.cors_allowed_origins) > 0 ? [1] : []
      content {
        allowed_origins           = var.cors_allowed_origins
        allowed_methods           = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
        allowed_headers           = ["authorization", "content-type", "idempotency-key", "x-request-id"]
        exposed_headers           = ["location", "retry-after", "x-correlation-id"]
        max_age_in_seconds        = 600
        allow_credentials_enabled = false
      }
    }
  }

  template {
    # No replicas until an application image is deployed: the placeholder can't pass activation on the app's port
    min_replicas                     = local.has_image ? var.min_replicas : 0
    max_replicas                     = var.max_replicas
    termination_grace_period_seconds = var.termination_grace_period_seconds

    container {
      name   = var.name
      image  = local.has_image ? var.image : var.placeholder_image
      cpu    = var.cpu
      memory = var.memory

      dynamic "env" {
        for_each = var.env
        content {
          name  = env.key
          value = env.value
        }
      }

      # Health probes target the application's endpoints, so they're only added once an application image runs
      dynamic "startup_probe" {
        for_each = local.has_image && var.startup_probe_path != "" ? [1] : []
        content {
          transport               = "HTTP"
          path                    = var.startup_probe_path
          port                    = var.target_port
          initial_delay           = 5
          interval_seconds        = 15
          failure_count_threshold = 10
        }
      }

      dynamic "liveness_probe" {
        for_each = local.has_image && var.liveness_probe_path != "" ? [1] : []
        content {
          transport               = "HTTP"
          path                    = var.liveness_probe_path
          port                    = var.target_port
          initial_delay           = 10
          interval_seconds        = 30
          failure_count_threshold = 3
        }
      }

      dynamic "readiness_probe" {
        for_each = local.has_image && var.readiness_probe_path != "" ? [1] : []
        content {
          transport               = "HTTP"
          path                    = var.readiness_probe_path
          port                    = var.target_port
          initial_delay           = 5
          interval_seconds        = 15
          failure_count_threshold = 3
        }
      }
    }

    dynamic "custom_scale_rule" {
      for_each = var.queue_scale_rule == null ? [] : [var.queue_scale_rule]
      content {
        name             = "vault-task-queue"
        custom_rule_type = "azure-queue"
        identity_id      = var.identity_id
        metadata = {
          accountName = custom_scale_rule.value.account_name
          queueName   = custom_scale_rule.value.queue_name
          queueLength = tostring(custom_scale_rule.value.queue_length)
        }
      }
    }

    dynamic "http_scale_rule" {
      for_each = local.http_scaling ? [1] : []
      content {
        name                = "http-scaler"
        concurrent_requests = "10"
      }
    }
  }
}

# azurerm has no resource for Container Apps authentication settings
resource "azapi_resource" "auth" {
  count     = var.auth_config == null ? 0 : 1
  type      = "Microsoft.App/containerApps/authConfigs@2025-01-01"
  name      = "current"
  parent_id = azurerm_container_app.this.id
  body      = { properties = var.auth_config }
}

output "id" {
  value = azurerm_container_app.this.id
}

output "fqdn" {
  value = azurerm_container_app.this.ingress[0].fqdn
}
