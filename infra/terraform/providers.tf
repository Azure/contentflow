terraform {
  required_version = ">= 1.9"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 5.16"
    }
    # Used where azurerm can't represent the resource exactly: the container apps (identity-based queue scaling) and
    # their authentication settings, and resources in another subscription (existing hub peering, existing DNS zones)
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.14"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.13"
    }
  }
}

# azd passes the subscription (ARM_SUBSCRIPTION_ID) and signs in with the Azure CLI or Azure Developer CLI credentials
provider "azurerm" {
  # Shared keys are disabled on the storage account
  storage_use_azuread = true

  features {
    resource_group {
      # azd owns the resource group; Application Insights adds a smart detection action group outside Terraform
      prevent_deletion_if_contains_resources = false
    }
    key_vault {
      # Purge protection keeps a deleted vault for 90 days; redeploying the environment recovers it
      purge_soft_delete_on_destroy    = false
      recover_soft_deleted_key_vaults = true
    }
    cognitive_account {
      purge_soft_delete_on_destroy = true
    }
    app_configuration {
      purge_soft_delete_on_destroy = true
      recover_soft_deleted         = true
    }
  }
}

provider "azapi" {}
