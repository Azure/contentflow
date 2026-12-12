# ContentFlow infrastructure

Bicep and Terraform templates and Azure Developer CLI (azd) hooks that deploy ContentFlow to Azure Container Apps with
Cosmos DB, Blob Storage, Key Vault, App Configuration, Azure AI Foundry and Application Insights. Both templates deploy the
same architecture from the same azd environment variables; Bicep is the default.

> **Full documentation:** [Deployment guide](../docs/03-deployment-guide.md) ·
> [Architecture](../docs/02-architecture.md) · [Security](../docs/04-security.md) ·
> [Configuration reference](../docs/12-configuration-reference.md) · [Troubleshooting](../docs/14-troubleshooting.md)

## Deployment modes

| Mode | `DEPLOYMENT_MODE` | Summary |
|---|---|---|
| Basic (default) | `basic` | Public endpoints protected by Microsoft Entra ID and RBAC; external Container Apps environment |
| Private | `private` | Workload VNet (created or existing), private endpoints with public access disabled, internal Container Apps environment, hub created (Bastion + Windows jumpbox) or an existing Azure Landing Zone hub reused |

Both modes support zone redundancy (`ENABLE_ZONE_REDUNDANCY`) and Container Apps authentication
(`ENABLE_CONTAINER_APPS_AUTH`, on by default).

## Bicep or Terraform

The provider is set in the `infra` section of [`azure.yaml`](../azure.yaml): `provider: bicep` with `path: infra/bicep`
(default), or `provider: terraform` with `path: infra/terraform` (needs Terraform 1.9+). Each azd environment stays on
the provider it was first provisioned with. See
[Choose Bicep or Terraform](../docs/03-deployment-guide.md#choose-bicep-or-terraform).

## Quick start

```bash
az login && azd auth login
azd env new <env-name>
azd env set AZURE_LOCATION westus3
azd env set AZURE_AI_FOUNDRY_LOCATION westus3
# azd env set DEPLOYMENT_MODE private
azd up
```

## Structure

```text
infra/
├── bicep/
│   ├── main.bicep              # Resource group–scoped template (both modes)
│   ├── main.parameters.json    # azd environment variable → parameter mappings
│   ├── main.json               # Compiled ARM template (kept in sync with main.bicep)
│   └── modules/
│       ├── network/            # Workload VNet, existing-VNet subnets, hub (Bastion, jumpbox, NAT), peering, private DNS
│       ├── private-endpoint.bicep
│       ├── container-apps-environment.bicep, container-app.bicep
│       ├── container-registry.bicep, cosmos.bicep, storage.bicep, key-vault.bicep
│       ├── app-config-store.bicep, app-config-store-keys.bicep, ai-foundry.bicep
│       ├── log-analytics-ws.bicep, app-insights.bicep, alerts.bicep, user-assigned-identity.bicep
├── terraform/
│   ├── main.tf, network.tf, apps.tf # Root configuration: core services, networking, Container Apps
│   ├── variables.tf, outputs.tf     # Inputs and the azd outputs (same names as Bicep)
│   ├── providers.tf                 # azurerm, azapi, time; provider features
│   ├── main.tfvars.json             # azd environment variable → Terraform variable mappings
│   ├── .terraform.lock.hcl          # Provider versions and checksums
│   └── modules/                     # One module per Azure service (see terraform/README.md)
└── scripts/
    ├── deployment_prereqs.py        # preprovision: validates mode inputs, pins the provider, generates the jumpbox password
    ├── entra_app_registrations.py   # pre/postprovision: Entra app registrations, roles, redirect URIs
    └── finalize_deployment.py       # postdeploy: first deployment re-provisions to apply replicas and probes
```

Hooks are wired in [`azure.yaml`](../azure.yaml); see [What `azd up` does](../docs/03-deployment-guide.md#what-azd-up-does).
