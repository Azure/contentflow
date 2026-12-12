# Deployment guide

This guide takes you from an empty subscription to a working ContentFlow deployment, in either deployment mode, and
covers what to plan beforehand, what each step does, how to verify the result, and how to operate the deployment
afterwards (updates, scaling, teardown and cost). It is written for CSAs who deploy ContentFlow with or for a customer.

## Contents

- [Deployment options at a glance](#deployment-options-at-a-glance)
- [Plan the deployment](#plan-the-deployment)
- [Prerequisites](#prerequisites)
- [Choose Bicep or Terraform](#choose-bicep-or-terraform)
- [What `azd up` does](#what-azd-up-does)
- [Basic mode](#basic-mode)
- [Private mode](#private-mode)
- [Zone redundancy](#zone-redundancy)
- [Container Apps authentication](#container-apps-authentication)
- [Microsoft Entra ID setup](#microsoft-entra-id-setup)
- [AI model configuration](#ai-model-configuration)
- [Deployment profiles](#deployment-profiles)
- [Verify the deployment](#verify-the-deployment)
- [Give users and workloads access](#give-users-and-workloads-access)
- [Day-2 changes](#day-2-changes)
- [Automating deployments (CI/CD)](#automating-deployments-cicd)
- [Tear down](#tear-down)
- [Cost](#cost)
- [Deployment checklist](#deployment-checklist)

## Deployment options at a glance

| | **Basic** (`DEPLOYMENT_MODE=basic`, default) | **Private** (`DEPLOYMENT_MODE=private`) |
|---|---|---|
| Best for | Evaluation, demos, development, internet-facing deployments | Enterprise production, regulated data |
| Service endpoints | Public; Entra ID and RBAC only (no keys) | Private endpoints; public network access disabled |
| Container Apps environment | External | Internal (VNet-only) |
| Virtual network | None (one is created only for zone redundancy) | Workload VNet, created or existing |
| Hub | — | Created (VNet, Bastion, Windows jumpbox) or an existing Azure Landing Zone hub, or none |
| How users reach the UI | Internet, Entra sign-in | From the network: Bastion + jumpbox, VPN/ExpressRoute through the hub |
| Typical duration of `azd up` | 15–20 minutes | 30–45 minutes |
| Zone redundancy, Container Apps authentication | Optional / on by default | Optional / on by default |

Both modes use the same template, the same Entra setup and the same application images. The template exists in
**Bicep** ([`infra/bicep`](../infra/bicep/), the default) and in **Terraform** ([`infra/terraform`](../infra/terraform/));
both deploy the same architecture from the same azd environment variables
([Choose Bicep or Terraform](#choose-bicep-or-terraform)). You choose the mode and options with azd environment
variables; every variable is listed in the
[Configuration reference](12-configuration-reference.md#azd-environment-variables-deployment).

## Plan the deployment

Work through these decisions with the customer before the first `azd up`. Some of them can't be changed later
without redeploying.

| Decision | Options | Changeable later? |
|---|---|---|
| Deployment mode | `basic`, `private` | Redeploy to a new environment |
| Region (`AZURE_LOCATION`) | Any region with Container Apps, Cosmos DB serverless and (for zone redundancy) availability zones | No (new environment) |
| AI region (`AZURE_AI_FOUNDRY_LOCATION`) | A region where the chat model, `gpt-5.2` and `text-embedding-3-large` (GlobalStandard) and Content Understanding are available; may differ from `AZURE_LOCATION` | No (new AI account) |
| Zone redundancy | `ENABLE_ZONE_REDUNDANCY` | No for the environment, Cosmos DB and Storage |
| Hub (private) | create, existing, none | Redeploy network |
| Address spaces (private) | Workload `10.20.0.0/22`, hub `10.10.0.0/22` by default; must not overlap peered networks | No (once peered) |
| DNS (private) | Zones created in the workload resource group, or central landing-zone zones | Yes, with care |
| Egress (private) | Platform-managed, or through the hub firewall (`HUB_FIREWALL_PRIVATE_IP`) | Yes |
| Entra app registrations | Created by the hook, or provided (`ENTRA_SETUP=false`) | Yes |
| Deployment profile | `full` (UI, worker, vaults) or `api-only` | Yes |
| Approval policy | `PIPELINE_APPROVAL_REQUIRED`, `PIPELINE_ALLOW_SELF_APPROVAL` | Yes |
| Retention | `EXECUTION_RETENTION_DAYS` (90) | Yes |
| Worker scaling | `WORKER_MAX_REPLICAS` (5), `WORKER_QUEUE_LENGTH_PER_REPLICA` (20) | Yes |

**Quota.** The default model deployments need, in the AI region: 100K TPM GlobalStandard for the chat model
(`gpt-6.1-sol`), 100K for `gpt-5.2` and 100K for `text-embedding-3-large`. Private mode with a created hub also needs
2 vCPUs of the jumpbox VM family. Check before deploying:

```bash
az cognitiveservices usage list -l <ai-region> -o table | grep -E "gpt-6.1-sol|gpt-5.2|text-embedding-3-large"
az vm list-usage -l <region> -o table | grep -E "Total Regional vCPUs|DSv4"
az vm list-skus -l <region> --size Standard_D2s_v4 --query "[].restrictions" -o json   # [] means available
```

**Azure Policy.** Review the customer's policy assignments for effects that block the template, for example denying
public network access (use private mode), requiring private endpoints (private mode), restricting VM SKUs (set
`JUMPBOX_VM_SIZE`) or restricting regions. Policies that disable local authentication are compatible: ContentFlow uses
Entra ID everywhere, and Container Apps logs flow through an Entra-authenticated diagnostic setting.

## Prerequisites

| Requirement | Details |
|---|---|
| Azure permissions | **Owner**, or **Contributor + User Access Administrator**, on the subscription or target resource group (the template creates role assignments) |
| Entra permissions | Permission to create app registrations (default user setting or *Application Developer*), unless you use [existing registrations](#use-existing-app-registrations) |
| Existing hub (private, `HUB_MODE=existing`) | *Network Contributor* on the hub VNet for peering, and *Private DNS Zone Contributor* on the resource group of existing `privatelink.*` zones, or a platform team that creates those links (`CONFIGURE_HUB_SIDE=false`, `LINK_VNET_TO_EXISTING_PRIVATE_DNS_ZONES=false`) |
| Tools | [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), [Azure Developer CLI](https://learn.microsoft.com/azure/developer/azure-developer-cli/install-azd) (current release), Python 3.10+ (runs the hooks), Git. For Terraform: [Terraform](https://developer.hashicorp.com/terraform/install) 1.9 or later |
| Docker | **Not required.** Images are built remotely with ACR Tasks (`remoteBuild: true` in [`azure.yaml`](../azure.yaml)) |

Sign in with **both** CLIs to the same tenant. The hooks call Microsoft Graph and Azure through `az`; azd itself uses
its own login unless you tell it to reuse the Azure CLI's:

```bash
az login --tenant <tenant-id>
az account set --subscription <subscription-id>
azd auth login --tenant-id <tenant-id>
# or make azd reuse the Azure CLI session:
azd config set auth.useAzCliAuth true
```

## Choose Bicep or Terraform

The infrastructure is available in two equivalent forms. Pick the one your team operates:

| | Bicep (default) | Terraform |
|---|---|---|
| Folder | [`infra/bicep`](../infra/bicep/) | [`infra/terraform`](../infra/terraform/) |
| azd variable mapping | `main.parameters.json` | `main.tfvars.json` (same variables and defaults) |
| Modules | Azure Verified Modules and Bicep resources | One readable module per Azure service; `azurerm` provider, with `azapi` for the container apps and their authentication settings (bodies that mirror the Azure resource) and for resources in another subscription |
| Resource group | Created by azd (`rg-<env>` by default) | Created by Terraform (`rg-<env>`, or `AZURE_RESOURCE_GROUP` if set) |
| State | Azure Resource Manager deployment history | Terraform state, local by default: `.azure/<env>/infra/terraform/terraform.tfstate` |
| Modes and options | Basic and private, hub create/existing/none, existing VNet, zone redundancy, Container Apps authentication, profiles | Same |

The provider is selected in [`azure.yaml`](../azure.yaml). azd reads it when it loads the project, so it can't come
from an azd environment variable. To deploy with Terraform, change the two lines of the `infra` section:

```yaml
infra:
  provider: terraform     # bicep (default) or terraform
  path: infra/terraform   # infra/bicep or infra/terraform
  module: main
```

Then use azd as usual (`azd env new`, `azd up`). Each azd environment is **pinned** to the provider it was first
provisioned with: the preprovision hook records `INFRA_PROVIDER` in the environment and stops if `azure.yaml` later
selects the other provider, so an environment is never deployed a second time by the other tool. Environments created
before Terraform support was added are recorded as `bicep`. To move an environment between providers, create a new
azd environment, deploy it, migrate the data, and remove the old one.

**Terraform state.** azd keeps the state locally under `.azure/<env>/` (git-ignored), which suits a single operator.
For a team or an automated pipeline, keep the state in Azure Storage: add a `backend "azurerm" {}` block to the
`terraform` block in [`providers.tf`](../infra/terraform/providers.tf) and a `provider.conf.json` next to it, which azd
renders with the environment's values and passes to `terraform init`:

```json
{
  "resource_group_name": "${RS_RESOURCE_GROUP}",
  "storage_account_name": "${RS_STORAGE_ACCOUNT}",
  "container_name": "${RS_CONTAINER_NAME}",
  "key": "${AZURE_ENV_NAME}.tfstate",
  "use_azuread_auth": true
}
```

Set `RS_RESOURCE_GROUP`, `RS_STORAGE_ACCOUNT` and `RS_CONTAINER_NAME` with `azd env set`, and grant the deploying
identity *Storage Blob Data Contributor* on the state container.

## What `azd up` does

`azd up` runs `azd provision` followed by `azd deploy`, with hooks defined in [`azure.yaml`](../azure.yaml):

```mermaid
flowchart TD
    A["preprovision hook"] --> A1["deployment_prereqs.py<br/>validate mode inputs,<br/>generate jumpbox password"]
    A1 --> A2["entra_app_registrations.py preprovision<br/>API + web app registrations,<br/>roles, scope, deployer role"]
    A2 --> B["Bicep deployment (main.bicep)<br/>or terraform apply (infra/terraform)"]
    B --> C["postprovision hook<br/>entra_app_registrations.py postprovision<br/>web redirect URIs + sign-in callback"]
    C --> D["deploy: remote builds in ACR Tasks<br/>api, worker, web images → Container Apps"]
    D --> E["postdeploy hook<br/>finalize_deployment.py<br/>(first deployment only: re-provision<br/>to apply replicas and health probes)"]
```

| Stage | Script | What it does |
|---|---|---|
| preprovision | [`deployment_prereqs.py`](../infra/scripts/deployment_prereqs.py) | Validates `DEPLOYMENT_MODE` (rejects the retired `ailz-integrated`), hub and VNet resource IDs, and the [provider pin](#choose-bicep-or-terraform). In private mode with a created jumpbox, generates `JUMPBOX_ADMIN_PASSWORD` into the azd environment (`.azure/<env>/.env`, git-ignored) |
| preprovision | [`entra_app_registrations.py preprovision`](../infra/scripts/entra_app_registrations.py) | Creates or updates `contentflow-api-<env>` (app roles, `user_impersonation` scope, v2 tokens, assignment required) and `contentflow-web-<env>` (SPA, pre-authorized); assigns the deploying user `ContentFlow.Admin`; stores `ENTRA_*` values in the azd environment |
| provision | Bicep or Terraform | Creates or updates all resources (idempotent). Terraform runs `terraform init`, `plan` and `apply` |
| postprovision | `entra_app_registrations.py postprovision` | Adds the web origin as SPA redirect URI and, with Container Apps authentication, `<web>/.auth/login/aad/callback` as a web redirect URI with ID token issuance |
| deploy | azd | Builds the three images with ACR Tasks and updates the container apps |
| postdeploy | [`finalize_deployment.py`](../infra/scripts/finalize_deployment.py) | On the first deployment the apps were created with a placeholder image, zero replicas and no probes; this runs `azd provision` once to apply replicas and health probes |

## Basic mode

### 1. Get the code and create an environment

```bash
git clone https://github.com/Azure/contentflow
cd contentflow
azd env new <env-name>                  # resource group: rg-<env-name>
azd env set AZURE_LOCATION westus3
azd env set AZURE_AI_FOUNDRY_LOCATION westus3
```

Use a short, unique environment name (for example `cf-contoso-dev`). It becomes part of the resource group and app
registration names.

### 2. Optional settings

```bash
azd env set ALERT_EMAIL ops@contoso.com              # operational alert e-mails
azd env set ENABLE_ZONE_REDUNDANCY true              # see "Zone redundancy" (decide now)
azd env set KEY_VAULT_ENABLE_PURGE_PROTECTION false  # dev/test only: lets you re-create the env with the same name
azd env set PIPELINE_ALLOW_SELF_APPROVAL true        # dev/test only: an author may approve own revisions
```

See [Microsoft Entra ID setup](#microsoft-entra-id-setup) and [AI model configuration](#ai-model-configuration) for
other common settings.

### 3. Deploy

```bash
azd up
```

azd prompts for the subscription if it isn't set. When it finishes it prints the endpoints:

```bash
azd env get-value WEB_ENDPOINT    # https://web-<token>.<domain>.<region>.azurecontainerapps.io
azd env get-value API_ENDPOINT
```

### 4. Sign in

Open `WEB_ENDPOINT`. Container Apps authentication redirects you to Microsoft Entra sign-in; then the app signs you in
with MSAL. The deploying user has `ContentFlow.Admin`. Continue with [Verify the deployment](#verify-the-deployment).

## Private mode

Private mode deploys the workload into a virtual network with no public data-plane endpoints:

- **Workload VNet** with a delegated Container Apps subnet and a private endpoint subnet (NSGs on both), created or
  existing.
- **Internal Container Apps environment** with a private DNS zone for its domain (`*.<domain>` → internal IP).
- **Private endpoints** for Storage (blob, queue), Cosmos DB, App Configuration, Key Vault, Container Registry
  (Premium) and AI Foundry. Public network access is disabled on all of them, except that the registry keeps an
  Entra-only public endpoint so azd's remote builds can push images (see [Container images](#container-images-in-private-mode)).
- **Private DNS zones** for every endpoint, created and linked to the workload and hub networks, or existing zones
  reused.
- **Hub**: created, existing, or none.

The architecture diagram is in [Architecture — Network topologies](02-architecture.md#private-mode).

### Address plan

| Network | Default | Minimum | Purpose |
|---|---|---|---|
| Workload VNet (`VNET_ADDRESS_PREFIX`) | `10.20.0.0/22` | — | Created VNet only |
| Container Apps subnet (`CONTAINER_APPS_SUBNET_PREFIX`) | `10.20.0.0/23` | `/27` (workload profiles); `/23` leaves room to scale | Delegated to `Microsoft.App/environments` |
| Private endpoint subnet (`PRIVATE_ENDPOINT_SUBNET_PREFIX`) | `10.20.2.0/24` | `/27` (the endpoints use about 11 IPs: Cosmos DB and the registry take 2, AI Foundry 3) | Private endpoints |
| Hub VNet (`HUB_VNET_ADDRESS_PREFIX`) | `10.10.0.0/22` | — | Created hub only |
| `AzureBastionSubnet` (`HUB_BASTION_SUBNET_PREFIX`) | `10.10.0.0/26` | `/26` | Azure Bastion |
| Jumpbox subnet (`HUB_JUMPBOX_SUBNET_PREFIX`) | `10.10.1.0/24` | `/29` | Windows jumpbox |

Change the defaults if they overlap networks that will be peered or connected.

### Option A: create a hub (default)

```bash
azd env new <env-name>
azd env set DEPLOYMENT_MODE private
azd env set AZURE_LOCATION westus3
azd env set AZURE_AI_FOUNDRY_LOCATION westus3
azd env set ENABLE_ZONE_REDUNDANCY true         # optional, decide now
azd up
```

This creates a hub VNet with Azure Bastion (Basic), a Windows Server 2025 jumpbox (`Standard_D2s_v4`, Trusted Launch,
no public IP; outbound internet through a NAT gateway) and peerings in both directions. To reach the app:

1. In the Azure portal open the jumpbox VM (`azd env get-value JUMPBOX_VM_NAME`) → **Connect** → **Bastion**.
2. Sign in as `contentflowadmin` with the password from `azd env get-value JUMPBOX_ADMIN_PASSWORD`.
3. On the jumpbox open Microsoft Edge and browse to `azd env get-value WEB_ENDPOINT`.

| Variable | Default | Use |
|---|---|---|
| `DEPLOY_BASTION` / `DEPLOY_JUMPBOX` | `true` / `true` | Skip either one |
| `JUMPBOX_VM_SIZE` | `Standard_D2s_v4` | Pick a size that isn't restricted in the region |
| `JUMPBOX_ADMIN_USERNAME` / `JUMPBOX_ADMIN_PASSWORD` | `contentflowadmin` / generated | Set your own password before provisioning if required |

### Option B: reuse an existing Azure Landing Zone hub

```bash
azd env new <env-name>
azd env set DEPLOYMENT_MODE private
azd env set HUB_MODE existing
azd env set EXISTING_HUB_VNET_RESOURCE_ID /subscriptions/<sub>/resourceGroups/<rg-hub>/providers/Microsoft.Network/virtualNetworks/<hub-vnet>
# Central privatelink.* zones (omit to create zones in the workload resource group)
azd env set EXISTING_PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID /subscriptions/<sub>/resourceGroups/<rg-dns>
# Optional: custom DNS (hub DNS resolver or firewall DNS proxy), firewall egress, hub gateway
azd env set VNET_DNS_SERVERS 10.0.0.4
azd env set HUB_FIREWALL_PRIVATE_IP 10.0.1.4
azd env set USE_HUB_GATEWAY true
azd up
```

What ContentFlow configures in this case:

| Item | Created by ContentFlow | Variable |
|---|---|---|
| Workload → hub peering | Always | `USE_HUB_GATEWAY` enables `useRemoteGateways` |
| Hub → workload peering | When `CONFIGURE_HUB_SIDE=true` (default) | Set `false` if the platform team owns hub changes |
| Links from the workload VNet to existing `privatelink.*` zones | When `LINK_VNET_TO_EXISTING_PRIVATE_DNS_ZONES=true` (default) | Set `false` when a hub DNS resolver answers for the zones |
| Private DNS zone for the Container Apps environment domain | Always, in the workload resource group; linked to the hub VNet when `CONFIGURE_HUB_SIDE=true` | Make it resolvable from your hub DNS |
| `0.0.0.0/0` route from the Container Apps subnet to the firewall | When `HUB_FIREWALL_PRIVATE_IP` is set | — |

The private DNS zones used (all must exist when you reuse central zones):
`privatelink.blob.core.windows.net`, `privatelink.queue.core.windows.net`, `privatelink.documents.azure.com`,
`privatelink.azconfig.io`, `privatelink.vaultcore.azure.net`, `privatelink.azurecr.io`,
`privatelink.cognitiveservices.azure.com`, `privatelink.openai.azure.com`, `privatelink.services.ai.azure.com`.
Some landing zones lack the queue or `services.ai` zones; create them first.

**Firewall egress.** With `HUB_FIREWALL_PRIVATE_IP`, all traffic from the Container Apps subnet goes through the hub
firewall. Allow at least:

| Destination | Why |
|---|---|
| `login.microsoftonline.com`, `login.microsoft.com` (service tag `AzureActiveDirectory`) | Token validation (signing keys) and Container Apps authentication |
| `mcr.microsoft.com`, `*.data.mcr.microsoft.com` (service tag `MicrosoftContainerRegistry`) | Platform and placeholder images |
| `*.ods.opinsights.azure.com`, `*.in.applicationinsights.azure.com`, `*.monitor.azure.com` (service tag `AzureMonitor`) | Telemetry |
| Any external system your pipelines call (web scraping targets, external APIs) | Pipeline-specific |

### Option C: use an existing workload VNet

```bash
azd env set EXISTING_VNET_RESOURCE_ID /subscriptions/<sub>/resourceGroups/<rg-net>/providers/Microsoft.Network/virtualNetworks/<spoke-vnet>
# Either the subnets already exist with these names (Container Apps subnet delegated to Microsoft.App/environments)…
azd env set CONTAINER_APPS_SUBNET_NAME snet-container-apps
azd env set PRIVATE_ENDPOINT_SUBNET_NAME snet-private-endpoints
# …or let ContentFlow create them
azd env set CREATE_SUBNETS_IN_EXISTING_VNET true
azd env set CONTAINER_APPS_SUBNET_PREFIX 10.30.0.0/23
azd env set PRIVATE_ENDPOINT_SUBNET_PREFIX 10.30.2.0/24
```

The VNet must be in the deployment subscription and region. Combine this with option A or B for the hub, or set
`HUB_MODE=none` when connectivity is handled elsewhere (for example a Virtual WAN hub you connect yourself).

### Browser access requirements

Users' browsers need to reach the web and API host names (through the hub and the environment's private DNS zone)
and `login.microsoftonline.com` (or your sovereign cloud authority) for sign-in. Everything else, including the
Monaco YAML editor and fonts, is served by the web app itself.

### Container images in private mode

azd builds images with ACR quick tasks. Quick tasks authenticate to the registry with a run token that the registry's
tasks network bypass doesn't cover, so by default the registry keeps its public endpoint for **pushes**. Access stays
Entra-only (admin user and anonymous pull disabled), and the apps **pull** through the private endpoint. For a fully
private registry:

```bash
azd env set ACR_PUBLIC_NETWORK_ACCESS Disabled
```

Then build and push from a machine inside the network (for example the jumpbox or a self-hosted build agent with
Docker), and run `azd deploy` from there.

### Managing data from outside the network

With public network access disabled, the portal and CLI can't read blobs, Cosmos DB items, Key Vault secrets or App
Configuration values from the internet. Do data-plane work from inside the network, for example add pipeline secrets
from the jumpbox:

```powershell
az login
az keyvault secret set --vault-name <kv-name> --name search-api-key --value "<value>"
```

App Configuration can't be written by ARM from outside the network either, so in private mode the deployment settings
are passed to the containers as environment variables (see the [Configuration reference](12-configuration-reference.md#how-configuration-flows)).

## Zone redundancy

Set `ENABLE_ZONE_REDUNDANCY=true` **before the first deployment** in a region with availability zones.

| Resource | Configuration | Note |
|---|---|---|
| Container Apps environment | `zoneRedundant`, VNet-integrated | Basic mode creates a VNet for it; the environment stays external |
| Container Apps | At least `ZONE_REDUNDANT_MIN_REPLICAS` (3) replicas of the API, web app and worker | Spread across zones |
| Cosmos DB | Zone-redundant region | Override with `COSMOS_ZONE_REDUNDANT=false` where zone-redundant capacity isn't available to the subscription (error `ServiceUnavailable … high demand … zonal redundant accounts`; request access at https://aka.ms/cosmosdbquota) |
| Storage | `Standard_ZRS` | — |
| Container Registry | Premium with zone redundancy | — |
| Key Vault, App Configuration | Zone-redundant by default in AZ regions | — |

The environment's zone redundancy, the Cosmos DB region configuration and the storage SKU can't be changed on existing
resources. To change them, deploy a new environment and migrate the data.

> [!TIP]
> If a first deployment fails with the Cosmos DB capacity error, the failed account remains in a `Failed` state and
> blocks re-creation. Delete it (`az cosmosdb delete -n cosmos-<token> -g rg-<env-name>`), set
> `COSMOS_ZONE_REDUNDANT=false`, and run `azd up` again.

## Container Apps authentication

`ENABLE_CONTAINER_APPS_AUTH=true` (default) adds Container Apps built-in authentication in front of both apps, in
addition to the API's own token and role validation:

- **API**: requests without a valid Entra token for the API (issuer, audience `api://<api-client-id>`, approved client
  application) get `401` before they reach the container. `/`, `/healthz` and `/readyz` stay anonymous for probes; CORS
  preflight requests are answered by the ingress.
- **Web app**: users sign in before any file (including `/config.js`) is served. The sign-in uses the ID token flow,
  so no client secret is needed.

The postprovision hook registers the sign-in callback and enables ID token issuance on the web registration. If you
manage registrations yourself, do this manually (see below). Disable with `ENABLE_CONTAINER_APPS_AUTH=false` only if a
gateway in front of the apps performs equivalent checks.

## Microsoft Entra ID setup

### Automatic (default)

The preprovision hook creates or updates, idempotently:

| App registration | Configuration |
|---|---|
| `contentflow-api-<env>` | Identifier URI `api://<appId>`; delegated scope `user_impersonation`; app roles `ContentFlow.Reader`, `Operator`, `Author`, `Approver`, `Admin` (assignable to users and applications); v2 access tokens; service principal with **assignment required** |
| `contentflow-web-<env>` | Single-page app; redirect URIs `http://localhost:8080`, `http://localhost:5173` and the deployed web origin; web redirect `<web>/.auth/login/aad/callback` with ID token issuance; requires and is pre-authorized for the API scope |

The deploying user gets `ContentFlow.Admin`. Change this with
`azd env set ENTRA_DEPLOYER_ROLES "ContentFlow.Author,ContentFlow.Operator"`. When the deployment runs as a service
principal, no user role is assigned.

### Use existing app registrations

If the customer's process requires registrations created by an identity team:

```bash
azd env set ENTRA_SETUP false
azd env set ENTRA_TENANT_ID <tenant-id>
azd env set ENTRA_API_CLIENT_ID <api-app-client-id>
azd env set ENTRA_WEB_CLIENT_ID <web-spa-client-id>
```

The registrations must match the table above: the API app needs the identifier URI `api://<api-app-client-id>`, the
`user_impersonation` scope and the five app roles **with the same values**; the web app needs the SPA redirect URIs,
the EasyAuth web redirect URI with ID token issuance, and permission to the API scope (pre-authorize it or grant admin
consent). Use [`entra_app_registrations.py`](../infra/scripts/entra_app_registrations.py) as the specification.

## AI model configuration

| Purpose | Variables | Defaults |
|---|---|---|
| Chat model for AI executors | `AI_MODEL_NAME`, `AI_MODEL_VERSION`, `AI_MODEL_DEPLOYMENT_NAME`, `AI_MODEL_SKU_NAME`, `AI_MODEL_CAPACITY` | `gpt-6.1-sol`, `2026-09-29`, model name, `GlobalStandard`, `100` |
| Content Understanding completion model | `AI_CU_COMPLETION_MODEL_*` | `gpt-5.2`, `2025-12-11`, `GlobalStandard`, `100` |
| Content Understanding embedding model | `AI_CU_EMBEDDING_MODEL_*` | `text-embedding-3-large`, `1`, `GlobalStandard`, `100` |

Change the chat model without code changes:

```bash
azd env set AI_MODEL_NAME <model>
azd env set AI_MODEL_VERSION <version>
azd provision
```

Provisioning deploys the models and passes `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT_NAME` and the
`AZURE_CONTENT_UNDERSTANDING_*` settings to the API and worker. AI executors use the deployment default unless a
pipeline sets `deployment_name`; deployments of retired models fall back to the default (list configurable with
`AZURE_OPENAI_RETIRED_DEPLOYMENTS`). If a model deployment already exists with a different SKU or capacity, set the
variables to its current values before `azd provision`, otherwise it is updated. Changing a model adds a deployment;
old deployments are not removed. Details: [Executor reference — AI analysis](executors/ai-analysis.md).

## Deployment profiles

| `DEPLOYMENT_PROFILE` | Deploys | Use when |
|---|---|---|
| `full` (default) | API, worker, web; vaults enabled | Interactive authoring, continuous processing |
| `api-only` | API only; vault routes disabled | Another system calls ContentFlow to execute approved pipelines; smallest attack surface |

With `api-only`, deploy only the API service (`azd deploy api`). Combine with `PIPELINE_AUTHORING_ENABLED=false` and
`EXECUTION_ALLOWED_PIPELINES` for an execute-only service.

## Verify the deployment

| Check | How | Expected |
|---|---|---|
| Resources | `az resource list -g rg-<env-name> -o table` | All resources `Succeeded` |
| App health | Portal → Container Apps → each app → **Revisions** | Latest revision *Running*, *Healthy*; API and worker min replicas running |
| Probes | `curl $(azd env get-value API_ENDPOINT)/healthz` (basic) | `{"status":"ok"}`; `/readyz` → `{"status":"ready"}` |
| Authentication | `curl -i $(azd env get-value API_ENDPOINT)/api/pipelines/` | `401` |
| Sign-in | Open `WEB_ENDPOINT` | Entra sign-in, then the ContentFlow home page |
| End-to-end | Upload a PDF to a prefix in the `content` container (`az storage blob upload --auth-mode login …`); in the UI adapt the *PDF Document Extraction* template to discover that prefix ([steps](05-web-ui-guide.md#start-from-a-template)), save, approve and execute it | Execution `completed`; executor outputs and `executions/<id>/result.json` present |
| Logs | Log Analytics: `ContainerAppConsoleLogs \| take 10` | Rows present (may take 5–10 minutes) |
| RBAC | `az role assignment list --assignee <id-<token> principal id> --all -o table` | Data-plane roles only (see [Security](04-security.md#managed-identities-and-rbac)) |

In private mode run the probe and UI checks from the jumpbox. Additional checks for private mode:

```powershell
# On the jumpbox: every dependency resolves to a private IP
Resolve-DnsName st<token>.blob.core.windows.net
Resolve-DnsName cosmos-<token>.documents.azure.com
Resolve-DnsName kv-<token>.vault.azure.net
```

```bash
# From the internet: data planes refuse access, app host names don't resolve
curl -s -o /dev/null -w "%{http_code}\n" https://st<token>.blob.core.windows.net/content?restype=container   # 403
nslookup api-<token>.<domain>                                                                               # NXDOMAIN
```

A walkthrough of the UI checks is in the [Web UI guide](05-web-ui-guide.md).

## Give users and workloads access

**Users and groups.** Assign app roles in **Microsoft Entra admin center → Enterprise applications →
`contentflow-api-<env>` → Users and groups**. Prefer groups (for example `ContentFlow-Authors`). Role meanings are in
[Security — Roles](04-security.md#roles-and-permissions).

**Workloads** (a Logic App, Function, AKS service…): assign an app role to the workload's managed identity or service
principal, and add its client ID to the approved callers:

```bash
API_SP_ID=$(az ad sp list --filter "appId eq '$(azd env get-value ENTRA_API_CLIENT_ID)'" --query "[0].id" -o tsv)
OPERATOR_ROLE_ID=58e0c369-22f9-450b-8276-0f4bb420d269   # ContentFlow.Operator
az rest --method POST --url "https://graph.microsoft.com/v1.0/servicePrincipals/$API_SP_ID/appRoleAssignedTo" \
  --body "{\"principalId\": \"<workload-sp-object-id>\", \"resourceId\": \"$API_SP_ID\", \"appRoleId\": \"$OPERATOR_ROLE_ID\"}"
azd env set AUTH_ALLOWED_CLIENT_APP_IDS <workload-client-id>   # comma-separated for several
azd provision
```

The workload requests a token for `api://<api-client-id>/.default`. Examples: [API reference — Authentication](09-api-reference.md#authentication).

**Browser apps on other origins** need `API_ADDITIONAL_CORS_ORIGINS` and their client ID in `AUTH_ALLOWED_CLIENT_APP_IDS`.

## Day-2 changes

| Change | Command | Notes |
|---|---|---|
| Application code (API, worker, web, library) | `azd deploy` (or `azd deploy api`) | Remote build; new revision; the API drains in-flight executions |
| Infrastructure or settings | `azd env set …` then `azd provision` | Re-provisioning keeps the deployed images (`SERVICE_*_IMAGE_NAME`) |
| New executor or catalog change | `azd deploy api`, then `azd deploy worker` | Bump the executor's `version` so the API upserts it into Cosmos DB |
| Model change | `azd env set AI_MODEL_*` then `azd provision` | See [AI model configuration](#ai-model-configuration) |
| Rotate a pipeline secret | Add a new Key Vault secret version | Values are cached for at most 5 minutes |
| Roll back | `azd deploy` from the previous commit, or activate the previous revision | Execution records are compatible across revisions |
| Scale | `WORKER_MAX_REPLICAS`, `ZONE_REDUNDANT_MIN_REPLICAS`, or the replica settings in `main.bicep` / `apps.tf`; worker processes via `NUM_*_WORKERS` | See [Operations](11-operations.md#scaling) |

> [!IMPORTANT]
> Role assignments removed from the template are **not** removed from existing deployments by `azd provision`.
> Environments created before the least-privilege changes may still grant the workload identity storage
> `Contributor`, `AcrPush`, `AcrDelete` or `Log Analytics Contributor`; remove them with `az role assignment delete`.
> Environments that used the retired `ailz-integrated` mode must be redeployed as `private`
> (`HUB_MODE=existing`, `EXISTING_HUB_VNET_RESOURCE_ID`, `EXISTING_PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID`).

## Automating deployments (CI/CD)

`azd pipeline config` creates a GitHub Actions or Azure DevOps pipeline that runs `azd up` with a federated
credential. Plan for:

- **Entra hook permissions.** The pipeline identity creates app registrations unless you pre-create them
  (`ENTRA_SETUP=false` with `ENTRA_*` values as pipeline variables), which is usually preferred in customer tenants.
- **Azure permissions.** Owner or Contributor + User Access Administrator on the resource group.
- **Variables.** Store every `azd env set` value as a pipeline variable; keep `JUMPBOX_ADMIN_PASSWORD` as a secret.
- **Private mode.** Remote builds work from hosted agents as long as the registry keeps its Entra-only public
  endpoint; a fully private registry needs a self-hosted agent in the network.

## Tear down

```bash
azd down --purge
```

| Item | Behaviour | Action |
|---|---|---|
| Resource group and resources | Deleted | — |
| AI Foundry account, App Configuration | Soft-deleted, then purged by `--purge` | — |
| Key Vault with purge protection (default) | Soft-deleted for 90 days; can't be purged; the name stays reserved | Re-deploying the **same** environment name, resource group and region fails until the retention period ends. Use a new environment name, or set `KEY_VAULT_ENABLE_PURGE_PROTECTION=false` for short-lived environments |
| Entra app registrations | **Not deleted** | `az ad app delete --id $(azd env get-value ENTRA_API_CLIENT_ID)` and the same for `ENTRA_WEB_CLIENT_ID` |
| Existing hub peering / DNS links (private, existing hub) | Bicep: hub-side peering and links in other resource groups remain. Terraform: removed by `terraform destroy` | Bicep: delete them in the hub and DNS resource groups |

`azd down` also removes the template's output values (endpoints, resource names) from the azd environment; your settings
(`DEPLOYMENT_MODE`, `HUB_MODE`, locations, models…) are kept, so `azd up` redeploys the same configuration. The
preprovision hook clears the `SERVICE_*_IMAGE_NAME` values left from the previous deployment, and `azd deploy` builds the
images again. With Terraform, set `AZURE_RESOURCE_GROUP` again if you used a custom resource group name.

With **Terraform**, `azd down` runs `terraform destroy`: it removes everything Terraform created (including the hub-side
peering and links to existing DNS zones), purges the AI Foundry account and the App Configuration store, and leaves a
Key Vault with purge protection soft-deleted. Re-deploying the same environment **recovers** that vault instead of
failing. The local state stays in `.azure/<env>/`; delete the environment folder when you no longer need it.

## Cost

ContentFlow's fixed cost is low in basic mode; private mode adds network components that bill per hour. Indicative
pay-as-you-go list prices (USD, West US 3, Azure Retail Prices API, December 2026 — always confirm with the
[pricing calculator](https://azure.microsoft.com/pricing/calculator/)):

| Item | Mode | Meter | Indicative monthly |
|---|---|---|---|
| Container Apps (Consumption) | Both | vCPU and memory per second (active ≈ $0.086/vCPU-h, idle ≈ $0.011/vCPU-h; memory ≈ $0.011/GiB-h) | API + worker + web minimum replicas (5 vCPU, 10 GiB): ≈ $120 idle to ≈ $390 fully active; ×3 with zone redundancy |
| Container Registry | Both | Standard $0.67/day, Premium $1.67/day | $20 (Standard) / $50 (Premium: private mode or ZR) |
| App Configuration Standard | Both | $1.20/day | ≈ $36 |
| Cosmos DB serverless | Both | Request units consumed + storage | Usually low single digits to tens of dollars for typical pilots |
| Storage, Key Vault, queue | Both | Capacity and operations | Usually low |
| Application Insights / Log Analytics | Both | Per GB ingested | Depends on volume; set daily caps for pilots |
| Azure AI Foundry models | Both | Tokens (GlobalStandard) | **Main variable cost**; driven by AI executors and Content Understanding |
| Azure Bastion Basic | Private, created hub | $0.19/hour | ≈ $140 |
| Windows jumpbox `D2s_v4` | Private, created hub | $0.188/hour (+ disk) | ≈ $137; deallocate when not in use |
| NAT gateway + 2 public IPs | Private, created hub | Typically ≈ $0.045/hour + data; IP $0.005/hour | ≈ $40 |
| Private endpoints (7) | Private | Typically ≈ $0.01/hour each + data processed | ≈ $50 |

Cost levers: use `api-only` when the UI and vaults aren't needed, deallocate the jumpbox, skip Bastion/jumpbox when
the customer has VPN/ExpressRoute, keep zone redundancy for production only, and size AI capacity and pipeline
concurrency to the workload.

## Deployment checklist

- [ ] Mode, region(s), zone redundancy and hub option agreed; address spaces don't overlap
- [ ] Model quota and VM SKU availability checked; Azure Policy reviewed
- [ ] Deployer has Owner (or Contributor + User Access Administrator) and can create app registrations (or registrations are provided)
- [ ] `az` and `azd` signed in to the same tenant
- [ ] Environment variables set (`azd env get-values` reviewed)
- [ ] `azd up` completed; postdeploy re-provision ran on the first deployment
- [ ] Verification table passed (probes, 401, sign-in, end-to-end execution, logs)
- [ ] Users/groups assigned app roles; workloads assigned roles and allowlisted
- [ ] `ALERT_EMAIL` set; alert rules reviewed
- [ ] For production: `PIPELINE_ALLOW_SELF_APPROVAL=false`, purge protection on, retention agreed, zone redundancy decided

Troubleshooting for deployment errors is in [Troubleshooting](14-troubleshooting.md#deployment).
