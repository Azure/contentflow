# ContentFlow Terraform

Terraform version of the ContentFlow infrastructure. It deploys the same architecture as [`../bicep`](../bicep/) from
the same azd environment variables. Select it in [`azure.yaml`](../../azure.yaml) (`provider: terraform`,
`path: infra/terraform`) and use azd as usual; see
[Choose Bicep or Terraform](../../docs/03-deployment-guide.md#choose-bicep-or-terraform).

## Files

| File | Contents |
|---|---|
| [`main.tf`](main.tf) | Naming, resource group, identities, monitoring, Storage, Cosmos DB, Key Vault, App Configuration, Container Registry, AI Foundry |
| [`network.tf`](network.tf) | Workload virtual network, hub, peering, private DNS zones, private endpoints (private mode) |
| [`apps.tf`](apps.tf) | Workload settings, Container Apps authentication, the environment and the API, worker and web apps |
| [`variables.tf`](variables.tf) | Inputs, grouped like the Bicep parameters |
| [`outputs.tf`](outputs.tf) | Outputs that azd stores in the environment (same names as Bicep; the hooks rely on them) |
| [`providers.tf`](providers.tf) | Provider versions and features |
| [`main.tfvars.json`](main.tfvars.json) | azd variable → Terraform variable mapping, with defaults (`${NAME=default}`) |

## Modules

| Module | Resources |
|---|---|
| [`monitoring`](modules/monitoring/main.tf) | Log Analytics workspace, Application Insights, alert rules and action group (existing workspace and component reusable) |
| [`network`](modules/network/main.tf) | Workload virtual network, or subnets in an existing one; network security groups; firewall route |
| [`hub`](modules/hub/main.tf) | Created hub: virtual network, Azure Bastion, NAT gateway, Windows jumpbox |
| [`private-dns`](modules/private-dns/main.tf) | `privatelink.*` zones and virtual network links, or links to existing zones in any subscription |
| [`storage`](modules/storage/main.tf) | Storage account, content container, task queue, retention rule, roles |
| [`cosmos`](modules/cosmos/main.tf) | Serverless Cosmos DB account, database, containers (with TTLs), data roles |
| [`key-vault`](modules/key-vault/main.tf) | Key Vault (RBAC), roles, audit logs |
| [`app-config`](modules/app-config/main.tf) | App Configuration store, roles, workload settings keys (basic mode) |
| [`container-registry`](modules/container-registry/main.tf) | Container Registry and AcrPull roles |
| [`ai-foundry`](modules/ai-foundry/main.tf) | AI Foundry account, project, model deployments, role, private endpoint |
| [`container-apps-environment`](modules/container-apps-environment/main.tf) | Container Apps environment, log routing, private DNS for an internal environment |
| [`container-app`](modules/container-app/main.tf) | One container app (used for the API, worker and web) and its Container Apps authentication; an `azapi` resource whose body mirrors the Azure resource |

## Run without azd

azd renders `main.tfvars.json` from the environment, runs the hooks (Entra app registrations, jumpbox password) and
builds the images. To plan without azd, provide the values yourself:

```bash
export ARM_SUBSCRIPTION_ID=<subscription-id>
terraform init
terraform plan -var environment_name=<env> -var location=<region> -var entra_api_client_id=<api-app-client-id> \
  -var entra_web_client_id=<web-app-client-id>
```
