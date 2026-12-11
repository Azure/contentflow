# ContentFlow infrastructure

Bicep templates and Azure Developer CLI (azd) hooks that deploy ContentFlow to Azure Container Apps with Cosmos DB,
Blob Storage, Key Vault, App Configuration, Azure AI Foundry and Application Insights.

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
└── scripts/
    ├── deployment_prereqs.py        # preprovision: validates mode inputs, generates the jumpbox password
    ├── entra_app_registrations.py   # pre/postprovision: Entra app registrations, roles, redirect URIs
    ├── finalize_deployment.py       # postdeploy: first deployment re-provisions to apply replicas and probes
    └── *.sh                         # legacy scripts (only post-deploy-api.sh is wired, and it only prints a message)
```

Hooks are wired in [`azure.yaml`](../azure.yaml); see [What `azd up` does](../docs/03-deployment-guide.md#what-azd-up-does).
