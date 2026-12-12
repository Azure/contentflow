# One Container App (API, worker or web), with optional Container Apps authentication.
# Before azd deploys the first application image, the app runs a placeholder image with no replicas and no health
# probes (the placeholder listens on another port); the next provision applies them (see finalize_deployment.py).
#
# The app is an azapi resource whose body mirrors the Azure resource (and the Bicep template): azurerm can't represent a
# queue scale rule that authenticates with a managed identity, so Terraform and Azure would otherwise disagree.

terraform {
  required_providers {
    azapi = { source = "Azure/azapi" }
  }
}

variable "name" { type = string }
variable "location" { type = string }
variable "resource_group_id" { type = string }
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

  # Health probes target the application's endpoints, so they're only added once an application image runs
  probe_settings = {
    Startup   = { path = var.startup_probe_path, initialDelaySeconds = 5, periodSeconds = 5, failureThreshold = 30 }
    Liveness  = { path = var.liveness_probe_path, initialDelaySeconds = 10, periodSeconds = 30, failureThreshold = 3 }
    Readiness = { path = var.readiness_probe_path, initialDelaySeconds = 5, periodSeconds = 15, failureThreshold = 3 }
  }
  probes = [
    for type, probe in local.probe_settings : {
      type                = type
      httpGet             = { path = probe.path, port = var.target_port }
      initialDelaySeconds = probe.initialDelaySeconds
      periodSeconds       = probe.periodSeconds
      failureThreshold    = probe.failureThreshold
    } if local.has_image && probe.path != ""
  ]

  # A queue rule, or an HTTP concurrency rule when the app can scale out
  queue_rules = var.queue_scale_rule == null ? [] : [{
    name = "vault-task-queue"
    azureQueue = {
      accountName = var.queue_scale_rule.account_name
      queueName   = var.queue_scale_rule.queue_name
      queueLength = var.queue_scale_rule.queue_length
      identity    = var.identity_id
    }
  }]
  http_rules = var.queue_scale_rule == null && var.max_replicas > var.min_replicas ? [{
    name = "http-scaler"
    http = { metadata = { concurrentRequests = "10" } }
  }] : []

  cors_policy = length(var.cors_allowed_origins) == 0 ? {} : {
    corsPolicy = {
      allowedOrigins   = var.cors_allowed_origins
      allowedMethods   = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
      allowedHeaders   = ["authorization", "content-type", "idempotency-key", "x-request-id"]
      exposeHeaders    = ["location", "retry-after", "x-correlation-id"]
      maxAge           = 600
      allowCredentials = false
    }
  }
}

resource "azapi_resource" "app" {
  type      = "Microsoft.App/containerApps@2025-01-01"
  name      = var.name
  parent_id = var.resource_group_id
  location  = var.location
  tags      = var.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [var.identity_id]
  }

  body = {
    properties = {
      environmentId       = var.environment_id
      workloadProfileName = "Consumption"
      configuration = {
        activeRevisionsMode = "Single"
        ingress = merge({
          external      = var.external_ingress
          targetPort    = var.target_port
          transport     = "auto"
          allowInsecure = false
          traffic       = [{ latestRevision = true, weight = 100 }]
        }, local.cors_policy)
        registries = [{ server = var.registry_server, identity = var.identity_id }]
      }
      template = {
        terminationGracePeriodSeconds = var.termination_grace_period_seconds
        containers = [{
          name      = var.name
          image     = local.has_image ? var.image : var.placeholder_image
          resources = { cpu = var.cpu, memory = var.memory }
          env       = [for key, value in var.env : { name = key, value = value }]
          probes    = local.probes
        }]
        scale = {
          # No replicas until an application image is deployed: the placeholder can't pass activation on the app's port
          minReplicas = local.has_image ? var.min_replicas : 0
          maxReplicas = var.max_replicas
          rules       = concat(local.queue_rules, local.http_rules)
        }
      }
    }
  }

  response_export_values = ["properties.configuration.ingress.fqdn"]
}

resource "azapi_resource" "auth" {
  count     = var.auth_config == null ? 0 : 1
  type      = "Microsoft.App/containerApps/authConfigs@2025-01-01"
  name      = "current"
  parent_id = azapi_resource.app.id
  body      = { properties = var.auth_config }
}

output "id" {
  value = azapi_resource.app.id
}

output "fqdn" {
  value = azapi_resource.app.output.properties.configuration.ingress.fqdn
}
