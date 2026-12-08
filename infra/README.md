# ContentFlow Infrastructure

This directory contains all infrastructure as code (IaC) and deployment scripts for ContentFlow on Azure.

## 🚀 Deployment Modes

ContentFlow supports **two deployment modes**, selected with `DEPLOYMENT_MODE`:

1. [Basic mode](#1️⃣-basic-mode-default) (`basic`, default)
2. [Private mode](#2️⃣-private-mode-enterprise) (`private`)

Both modes support [zone redundancy](#zone-redundancy) and [Container Apps authentication](#container-apps-authentication-easyauth).

## Deployment Modes Comparison

| Feature | Basic mode | Private mode |
|---------|-----------|--------------|
| **Service endpoints** | 🌐 Public, Entra ID only | 🔒 Private endpoints; public network access disabled |
| **Container Apps environment** | External | Internal (reachable only from the network) |
| **Virtual network** | None (one is created only for zone redundancy) | Workload VNet: created or existing |
| **Hub network** | — | Created (VNet, Bastion, Windows jumpbox) or an existing Azure Landing Zone hub |
| **DNS** | Public DNS | Private DNS zones: created and linked, or existing landing-zone zones |
| **User access** | Internet (Entra sign-in) | From the network: Bastion + jumpbox, VPN/ExpressRoute through the hub |
| **Cost** | Lower | Higher (private endpoints, Premium registry, Bastion, jumpbox) |
| **Best for** | Evaluation, development, internet-facing deployments | Enterprise production |

---

## Prerequisites

Before deploying, ensure you have:

✅ **Azure Subscription** - Owner (or Contributor + User Access Administrator) on the target resource group  
✅ **Microsoft Entra ID** - Permission to create app registrations (or see `ENTRA_SETUP=false`)  
✅ **Azure CLI** - `az` command-line tool  
✅ **Azure Developer CLI** - `azd` command-line tool  
✅ **Python 3** - Runs the `preprovision`/`postprovision` hooks  
✅ **Git** - For cloning the repository

Container images are built remotely with ACR Tasks, so a local Docker daemon is not required.

**For private mode with an existing hub:** network permissions on the hub virtual network (peering) and on
the resource group of the existing private DNS zones (`Private DNS Zone Contributor`), or ask the platform
team to create the hub-side peering and DNS links (`CONFIGURE_HUB_SIDE=false`, `LINK_VNET_TO_EXISTING_PRIVATE_DNS_ZONES=false`).

**Verify tools are installed:**
```shell
az --version
azd --version
```

---

### 1️⃣ Basic Mode (Default)

**What it does**: Deploys ContentFlow with public endpoints that only accept Microsoft Entra ID–authenticated callers.

```bash
# Step 1: Clone repository
git clone https://github.com/Azure/contentflow
cd contentflow

# Step 2: Authenticate
az login
azd auth login

# Step 3: Deploy
azd up
```

**What Gets Deployed:**
- Container Apps (API, worker, web) in an external Container Apps environment; the worker has internal ingress only
- Container Apps authentication on the API (bearer token required) and web app (sign-in required)
- Container Registry, Storage Account, Cosmos DB, App Configuration, Key Vault and AI Foundry, with local
  authentication disabled where supported and RBAC for the workload identity
- Log Analytics, Application Insights and alert rules
- No virtual network (unless [zone redundancy](#zone-redundancy) is enabled)

**Duration:** 10-15 minutes

---

### 2️⃣ Private Mode (Enterprise)

**What it does**: Deploys ContentFlow into a workload (spoke) virtual network with no public data-plane endpoints,
connected to a hub network that is either created or an existing Azure Landing Zone hub.

```
                 Hub VNet (created, or existing ALZ hub)            Workload VNet (created or existing)
          ┌──────────────────────────────────────────┐   peering   ┌──────────────────────────────────────────────┐
 Users ──►│ Azure Bastion ──► Windows jumpbox         │◄──────────►│ snet-container-apps (internal environment)    │
 (portal) │ NAT gateway (jumpbox egress)              │            │   api · web · worker                          │
          │ [existing hub: firewall, VPN/ER gateway,  │            │ snet-private-endpoints                        │
          │  DNS resolver, central private DNS zones] │            │   Storage blob/queue · Cosmos DB · App Config │
          └──────────────────────────────────────────┘            │   Key Vault · Container Registry · AI Foundry │
                                                                    └──────────────────────────────────────────────┘
 Private DNS zones (privatelink.*, and the Container Apps environment domain) are linked to both networks.
```

**What Gets Deployed:**
- **Workload VNet** (`10.20.0.0/22` by default) with a delegated Container Apps subnet and a private endpoint
  subnet (NSGs on both), or the subnets of an existing VNet
- **Internal Container Apps environment** and a private DNS zone for its domain (`*.<domain>` → internal IP)
- **Private endpoints** for Storage (blob, queue), Cosmos DB, App Configuration, Key Vault, Container Registry
  (Premium) and AI Foundry; public network access disabled on all of them except the registry (see below)
- **Private DNS zones** for every endpoint, created and linked to the workload and hub networks — or existing
  landing-zone zones reused
- **Hub**: a created hub VNet (`10.10.0.0/22`) with Azure Bastion (Basic) and a Windows Server 2025 jumpbox
  (no public IP; outbound through a NAT gateway), or peering to an existing hub
- The deployment settings reach the apps as environment variables (in basic mode they are also written to App
  Configuration, which overrides them; in private mode ARM cannot write App Configuration data from outside the
  network, so manage overrides from inside it)
- **Container images**: azd builds them remotely with ACR quick tasks, which push over the registry's public endpoint
  (Microsoft Entra ID only; admin user and anonymous pull disabled), while the apps pull through the private endpoint.
  Quick tasks authenticate with a run token that the registry's tasks network bypass does not cover, so for a fully
  private registry set `ACR_PUBLIC_NETWORK_ACCESS=Disabled` and push images from inside the network

#### Option A: Create a hub (default)

```bash
azd env new contentflow-private
azd env set DEPLOYMENT_MODE private
azd env set AZURE_LOCATION westus3
# Optional: zone redundancy (set before the first deployment)
azd env set ENABLE_ZONE_REDUNDANCY true
azd up
```

The `preprovision` hook generates the jumpbox administrator password into the azd environment
(`JUMPBOX_ADMIN_PASSWORD`, stored in `.azure/<env>/.env`, which is git-ignored). To use the app:

1. Azure portal → the jumpbox VM (`azd env get-value JUMPBOX_VM_NAME`) → **Connect** → **Bastion**.
2. Sign in as `contentflowadmin` with `azd env get-value JUMPBOX_ADMIN_PASSWORD`.
3. Open Microsoft Edge on the jumpbox and browse to `azd env get-value WEB_ENDPOINT`.

Set `DEPLOY_BASTION=false` / `DEPLOY_JUMPBOX=false` to skip them, or `HUB_MODE=none` to deploy only the
workload network (for example when connectivity is provided by a virtual WAN hub you peer yourself).

#### Option B: Reuse an existing Azure Landing Zone hub

```bash
azd env new contentflow-private
azd env set DEPLOYMENT_MODE private
azd env set HUB_MODE existing
azd env set EXISTING_HUB_VNET_RESOURCE_ID /subscriptions/<sub>/resourceGroups/<rg-hub>/providers/Microsoft.Network/virtualNetworks/<hub-vnet>
# Central privatelink.* zones of the landing zone (omit to create the zones in the workload resource group)
azd env set EXISTING_PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID /subscriptions/<sub>/resourceGroups/<rg-dns>
# Optional: hub DNS resolver / firewall DNS proxy, egress through the hub firewall, hub gateway
azd env set VNET_DNS_SERVERS 10.0.0.4
azd env set HUB_FIREWALL_PRIVATE_IP 10.0.1.4
azd env set USE_HUB_GATEWAY true
azd up
```

With an existing hub, ContentFlow creates the workload-to-hub peering and, when `CONFIGURE_HUB_SIDE=true`
(default), the hub-to-workload peering and the hub VNet links of the zones it creates. A private DNS zone for
the Container Apps environment domain is always created in the workload resource group; make it resolvable
from your hub DNS (it is linked to the hub VNet when `CONFIGURE_HUB_SIDE=true`).

**Egress through a hub firewall** (`HUB_FIREWALL_PRIVATE_IP`): the Container Apps subnet gets a `0.0.0.0/0` route
to the firewall. Allow at least: Microsoft Entra ID (`login.microsoftonline.com`, `login.microsoft.com` — token
validation and sign-in), `mcr.microsoft.com` and `*.data.mcr.microsoft.com` (platform images), Azure Monitor
(`*.ods.opinsights.azure.com`, `*.in.applicationinsights.azure.com`) and the service tags `AzureActiveDirectory`,
`AzureMonitor` and `MicrosoftContainerRegistry`. Without it, the environment uses its platform-managed egress.

#### Option C: Use an existing workload virtual network

```bash
azd env set EXISTING_VNET_RESOURCE_ID /subscriptions/<sub>/resourceGroups/<rg-net>/providers/Microsoft.Network/virtualNetworks/<spoke-vnet>
# Either the subnets already exist with these names (the Container Apps subnet delegated to Microsoft.App/environments)...
azd env set CONTAINER_APPS_SUBNET_NAME snet-container-apps
azd env set PRIVATE_ENDPOINT_SUBNET_NAME snet-private-endpoints
# ...or let ContentFlow create them
azd env set CREATE_SUBNETS_IN_EXISTING_VNET true
azd env set CONTAINER_APPS_SUBNET_PREFIX 10.30.0.0/23
azd env set PRIVATE_ENDPOINT_SUBNET_PREFIX 10.30.2.0/24
```

The existing VNet must be in the deployment subscription and region. Combine with option A or B for the hub.

#### Private mode settings

| azd environment variable | Default | Description |
|---|---|---|
| `DEPLOYMENT_MODE` | `basic` | `basic` or `private` |
| `EXISTING_VNET_RESOURCE_ID` | *(empty)* | Existing workload VNet; empty creates `vnet-<token>` |
| `CREATE_SUBNETS_IN_EXISTING_VNET` | `false` | Create the subnets in the existing VNet |
| `VNET_ADDRESS_PREFIX` | `10.20.0.0/22` | Address space of the created workload VNet |
| `CONTAINER_APPS_SUBNET_NAME` / `_PREFIX` | `snet-container-apps` / `10.20.0.0/23` | Container Apps subnet (at least /27) |
| `PRIVATE_ENDPOINT_SUBNET_NAME` / `_PREFIX` | `snet-private-endpoints` / `10.20.2.0/24` | Private endpoint subnet |
| `VNET_DNS_SERVERS` | *(empty)* | Custom DNS servers of the created workload VNet (comma-separated) |
| `HUB_MODE` | `create` | `create`, `existing` or `none` |
| `HUB_VNET_ADDRESS_PREFIX` | `10.10.0.0/22` | Address space of the created hub |
| `HUB_BASTION_SUBNET_PREFIX` / `HUB_JUMPBOX_SUBNET_PREFIX` | `10.10.0.0/26` / `10.10.1.0/24` | Created hub subnets |
| `DEPLOY_BASTION` / `DEPLOY_JUMPBOX` | `true` / `true` | Bastion (Basic) and Windows jumpbox in the created hub |
| `JUMPBOX_VM_SIZE` | `Standard_D2s_v4` | Jumpbox size |
| `JUMPBOX_ADMIN_USERNAME` / `JUMPBOX_ADMIN_PASSWORD` | `contentflowadmin` / generated | Jumpbox local administrator |
| `EXISTING_HUB_VNET_RESOURCE_ID` | *(empty)* | Existing hub VNet (`HUB_MODE=existing`) |
| `CONFIGURE_HUB_SIDE` | `true` | Create the hub-to-workload peering and hub DNS links |
| `USE_HUB_GATEWAY` | `false` | Use the hub VPN/ExpressRoute gateway (gateway transit) |
| `EXISTING_PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID` | *(empty)* | Resource group of existing `privatelink.*` zones; empty creates them |
| `LINK_VNET_TO_EXISTING_PRIVATE_DNS_ZONES` | `true` | Link the workload VNet to the existing zones |
| `HUB_FIREWALL_PRIVATE_IP` | *(empty)* | Route Container Apps egress through the hub firewall |
| `ACR_PUBLIC_NETWORK_ACCESS` | *(empty: `Enabled`)* | `Disabled` for a fully private registry (images must then be pushed from inside the network) |

> **Data-plane access from outside the network**: with public network access disabled, the Azure portal and
> CLI cannot read blobs, Cosmos DB items, Key Vault secrets or App Configuration values from the internet.
> Manage them from the jumpbox (or another machine on the network). For example, add pipeline secrets with
> `az keyvault secret set` from the jumpbox.

**Duration:** 25-40 minutes (Bastion and private endpoints add provisioning time)

---

## Zone redundancy

Set `ENABLE_ZONE_REDUNDANCY=true` **before the first deployment** in a region with availability zones:

| Resource | Zone-redundant configuration |
|---|---|
| Container Apps environment | `zoneRedundant`; needs a virtual network, so basic mode also creates `vnet-<token>` (the environment stays external) |
| Container Apps | At least `ZONE_REDUNDANT_MIN_REPLICAS` (default `3`) replicas for the API, web app and worker, spread across zones |
| Cosmos DB | Zone-redundant region (`COSMOS_ZONE_REDUNDANT` overrides it: `false` where the region has no zone-redundant Cosmos DB capacity for your subscription — the deployment fails with `ServiceUnavailable ... high demand ... zonal redundant accounts`; request access at https://aka.ms/cosmosdbquota) |
| Storage | `Standard_ZRS` |
| Container Registry | Premium with zone redundancy |
| Key Vault, App Configuration | Zone-redundant by default in regions with availability zones |

The zone redundancy of the Container Apps environment, Cosmos DB region and Storage SKU cannot be changed on
existing resources. To convert an existing deployment, deploy a new environment (or migrate the data) instead of
re-provisioning the existing one.

## Container Apps authentication (EasyAuth)

With `ENABLE_CONTAINER_APPS_AUTH=true` (default), Container Apps built-in authentication adds a platform-level
check in front of the apps, in addition to the API's own token and role validation:

- **API**: requests without a valid Microsoft Entra token for the API (issuer, audience `api://<api-client-id>`)
  get `401` before they reach the container. Tokens must come from approved client applications (the web app
  and `AUTH_ALLOWED_CLIENT_APP_IDS`). `/`, `/healthz` and `/readyz` stay anonymous for probes; CORS preflight
  requests are answered by the ingress.
- **Web app**: users sign in with Entra ID before the single-page app is served. No client secret is used
  (ID token flow); the `postprovision` hook registers `<web>/.auth/login/aad/callback` as a web redirect URI
  and enables ID token issuance on the web app registration.

---

## Structure

```
infra/
├── bicep/                     # Bicep infrastructure templates
│   ├── main.bicep             # Main template (resource group-scoped)
│   ├── main.parameters.json   # Parameters file (azd environment mappings)
│   └── modules/               # Reusable Bicep modules
│       ├── network/           # Workload VNet, existing-VNet subnets, hub (Bastion, jumpbox), peering, private DNS
│       ├── private-endpoint.bicep
│       ├── container-app.bicep
│       ├── app-config-store.bicep
│       ├── app-insights.bicep
│       ├── container-apps-environment.bicep
│       ├── container-registry.bicep
│       ├── cosmos-db.bicep
│       ├── log-analytics-ws.bicep
│       ├── storage.bicep
│       ├── user-assigned-identity.bicep
│       └── ai-foundry.bicep
└── scripts/                   # Deployment automation scripts
    ├── deployment_prereqs.py  # preprovision: validates the deployment mode, generates the jumpbox password
    ├── entra_app_registrations.py  # pre/postprovision: Entra app registrations and redirect URIs
    ├── pre-provision.sh       # Pre-provisioning checks
    ├── post-provision.sh      # Post-provisioning setup
    ├── pre-deploy.sh          # Pre-deployment validation
    ├── post-deploy.sh         # Post-deployment summary
    ├── post-deploy-api.sh     # API-specific post-deploy
    └── post-deploy-worker.sh  # Worker-specific post-deploy
```

## Bicep Templates

### main.bicep
Main infrastructure template that provisions:
- Resource Group (if not already existing)
- Managed Identity (for Container Apps)
- Container Registry
- Container Apps Environment
- Storage Account (blob + queue)
- Cosmos DB with all required containers
- App Configuration Store
- AI Foundry Hub & Project
- Log Analytics & Application Insights (created in both modes unless existing ones are supplied)
- Key Vault for pipeline secrets (RBAC, soft delete, purge protection)
- Operational alert rules (failed, abandoned and recovered executions, API errors, auth failures)
- Container Apps (api; plus worker and web in the `full` deployment profile)
- Least-privilege role assignments (see [Authentication, authorization and enterprise controls](#authentication-authorization-and-enterprise-controls))

**Scope**: Resource Group-level deployment  
**Compatible**: Azure Developer CLI (azd)

### Modules

Each module is a reusable component:
- **app-config-store.bicep**: App Configuration with key-values
- **app-insights.bicep**: Application Insights for monitoring
- **container-app.bicep**: Creates a Container App with configurable settings
- **container-apps-environment.bicep**: Container Apps Environment
- **container-registry.bicep**: Azure Container Registry
- **cosmos-db.bicep**: Cosmos DB account with containers
- **log-analytics-ws.bicep**: Log Analytics Workspace
- **storage.bicep**: Storage Account with blob container and queue
- **user-assigned-identity.bicep**: Managed Identity
- **key-vault.bicep**: Key Vault for `${keyvault:<secret-name>}` references in executor settings
- **alerts.bicep**: Scheduled query alert rules and an optional e-mail action group
- **private-endpoint.bicep**: Private endpoint with its private DNS zone group (private mode)
- **network/workload-vnet.bicep**: Workload VNet with the Container Apps and private endpoint subnets
- **network/existing-vnet-subnets.bicep**: ContentFlow subnets in an existing VNet
- **network/hub-network.bicep**: Created hub VNet with Azure Bastion, a Windows jumpbox and a NAT gateway
- **network/vnet-peering.bicep**: Hub/workload VNet peering
- **network/private-dns-zones.bicep**: `privatelink.*` zones (created or existing) and their VNet links
- **network/container-apps-private-dns.bicep**: Private DNS zone for an internal Container Apps environment
- **ai-foundry.bicep**: AI Foundry Hub and Project, plus the configurable chat and Content Understanding model deployments (see [AI Model Configuration](#ai-model-configuration))

## Scripts

Scripts are designed to run as azd hooks.

### Hook Execution Order

0. **deployment_prereqs.py** and **entra_app_registrations.py preprovision / postprovision** (wired in
   `azure.yaml`) - Validate the deployment mode inputs, generate the jumpbox password (private mode), create or
   update the Microsoft Entra app registrations before provisioning, and register the web app origin and the
   Container Apps sign-in callback as redirect URIs afterwards. See [Authentication, authorization and enterprise controls](#authentication-authorization-and-enterprise-controls).

1. **pre-provision.sh** - Before infrastructure provisioning
   - Checks for required tools (az, azd)
   - Verifies Azure authentication

2. **Infrastructure Provisioning** (azd provision)
   - Deploys Bicep templates
   - Creates all Azure resources

3. **post-provision.sh** - After infrastructure provisioning
   - Creates storage queue
   - Displays resource information

4. **pre-deploy.sh** - Before service deployment
   - Validates infrastructure exists

5. **Service Deployment** (azd deploy)
   - Builds the images remotely with ACR Tasks (`remoteBuild: true`; no local Docker daemon needed). In
     private mode the registry has public network access disabled and ACR Tasks reach it through the tasks
     network-bypass policy (`networkRuleBypassAllowedForTasks`)
   - Updates Container Apps

6. **finalize_deployment.py** (global `postdeploy` hook) - On the first deployment only, re-runs `azd provision`
   once the images exist to apply replicas and health probes

7. **post-deploy-{service}.sh** - After each service deployment
   - Service-specific post-deployment tasks

8. **post-deploy.sh** - After all services deployed
   - Displays endpoints and next steps

## Detailed AZD Usage

### Full Deployment (Mode 1 - Recommended)

Deploy everything with a single command:

```bash
azd up
```

**What happens:**
1. ✅ Checks for required tools and Azure authentication
2. ✅ Provisions all Azure infrastructure (Container Apps, Storage, Cosmos DB, etc.)
3. ✅ Builds Docker images for all services
4. ✅ Pushes images to Azure Container Registry
5. ✅ Deploys services to Container Apps
6. ✅ Configures application settings
7. ✅ Displays deployment summary with URLs

**Timeline:**
- First deployment: 10-15 minutes
- Subsequent deployments: 5-10 minutes

**Output:** Service URLs and connection information

---

### Infrastructure Only (Mode 2a)

Provision Azure resources without deploying services:

```bash
azd provision
```

**What happens:**
1. ✅ Creates Resource Group
2. ✅ Deploys Bicep templates
3. ✅ Provisions all Azure services:
   - Container Apps Environment
   - Container Registry
   - Storage Account
   - Cosmos DB
   - App Configuration
   - Application Insights
   - Log Analytics

**When to use:**
- Setting up infrastructure for team review
- Separating infrastructure and application deployment
- Iterating on infrastructure changes

**Next step:** Run `azd deploy` when ready to deploy services

---

### Deploy Services Only (Mode 2b)

Deploy/update services to existing infrastructure:

```bash
azd deploy
```

**Prerequisites:** Infrastructure must already exist (from `azd provision`)

**What happens:**
1. ✅ Builds Docker images
2. ✅ Pushes to Container Registry
3. ✅ Updates Container Apps with new images
4. ✅ Restarts services with new configuration

**When to use:**
- Updating application code
- Changing service configuration
- Testing new builds without recreating infrastructure

---

### Update Infrastructure Only

Modify infrastructure without redeploying services:

```bash
# Edit infrastructure files
# Then redeploy infrastructure
azd provision

# Services will continue running with existing deployment
```

---

### View Deployed Resources

```bash
# Get resource group name
azd env get-value AZURE_RESOURCE_GROUP

# List all resources
az resource list \
  --resource-group <resource-group-name> \
  --output table

# Get service URLs
azd env get-values
```

---

## Environment Variables

The infrastructure sets these key outputs:

- `AZURE_LOCATION` - Azure region
- `AZURE_RESOURCE_GROUP` - Resource group name
- `AZURE_CONTAINER_REGISTRY_ENDPOINT` - ACR login server (new or existing)
- `AZURE_CONTAINER_REGISTRY_NAME` - ACR name (new or existing)
- `COSMOS_DB_ENDPOINT` - Cosmos DB endpoint
- `STORAGE_ACCOUNT_NAME` - Storage account name
- `APP_CONFIG_ENDPOINT` - App Configuration endpoint
- `API_ENDPOINT` - API service URL
- `WORKER_ENDPOINT` - Worker service URL
- `WEB_ENDPOINT` - Web application URL
- `AZURE_OPENAI_ENDPOINT` - Azure OpenAI endpoint of the AI Foundry account
- `AZURE_OPENAI_DEPLOYMENT_NAME` - Default chat model deployment used by AI executors
- `AZURE_CONTENT_UNDERSTANDING_ENDPOINT` - Content Understanding endpoint of the AI Foundry account
- `AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT` - Completion model deployment used by Content Understanding
- `AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT` - Embedding model deployment used by Content Understanding

## AI Model Configuration

ContentFlow's AI executors (summarization, entity extraction, classification, PII detection, translation, cross-document comparison, etc.) use one chat model per deployment. It defaults to **`gpt-6.1-sol`** and can be changed per azd environment without code changes:

| azd environment variable | Default | Description |
|---|---|---|
| `AI_MODEL_NAME` | `gpt-6.1-sol` | Model deployed to the AI Foundry account |
| `AI_MODEL_VERSION` | `2026-09-29` | Model version (must match `AI_MODEL_NAME`) |
| `AI_MODEL_DEPLOYMENT_NAME` | model name | Deployment name for the model |
| `AI_MODEL_SKU_NAME` | `GlobalStandard` | Deployment SKU |
| `AI_MODEL_CAPACITY` | `100` | Capacity in thousands of tokens per minute |

```bash
# Example: switch this deployment to a different model
azd env set AI_MODEL_NAME gpt-6.2-sol
azd env set AI_MODEL_VERSION 2026-11-17
azd provision
```

Provisioning deploys the model and passes `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_DEPLOYMENT_NAME` to the API and worker containers. At runtime each AI executor resolves its model as follows:

1. `deployment_name` set on the executor in the pipeline (optional)
2. `AZURE_OPENAI_DEPLOYMENT_NAME` (the deployment default)
3. `gpt-6.1-sol`

Invalid names, unresolved `${...}` placeholders and deployments of retired models (`gpt-4.1-mini`, `gpt-4.1`, `gpt-4.1-nano`) fall back to the deployment default with a warning. Override the retired list with a comma-separated `AZURE_OPENAI_RETIRED_DEPLOYMENTS` container environment variable (set it to an empty string to disable the fallback). Likewise, an empty executor `endpoint` uses `AZURE_OPENAI_ENDPOINT`.

### Content Understanding models

Azure Content Understanding only supports specific model families, so its models are configured separately from the chat model. They default to the **GPT-5.2** family: `gpt-5.2` for completion and `text-embedding-3-large` for embeddings.

| azd environment variable | Default | Description |
|---|---|---|
| `AI_CU_COMPLETION_MODEL_NAME` | `gpt-5.2` | Completion model used by Content Understanding analyzers |
| `AI_CU_COMPLETION_MODEL_VERSION` | `2025-12-11` | Completion model version |
| `AI_CU_COMPLETION_MODEL_DEPLOYMENT_NAME` | model name | Deployment name for the completion model |
| `AI_CU_COMPLETION_MODEL_SKU_NAME` | `GlobalStandard` | Completion deployment SKU |
| `AI_CU_COMPLETION_MODEL_CAPACITY` | `100` | Completion capacity in thousands of tokens per minute |
| `AI_CU_EMBEDDING_MODEL_NAME` | `text-embedding-3-large` | Embedding model used by Content Understanding analyzers |
| `AI_CU_EMBEDDING_MODEL_VERSION` | `1` | Embedding model version |
| `AI_CU_EMBEDDING_MODEL_DEPLOYMENT_NAME` | model name | Deployment name for the embedding model |
| `AI_CU_EMBEDDING_MODEL_SKU_NAME` | `GlobalStandard` | Embedding deployment SKU |
| `AI_CU_EMBEDDING_MODEL_CAPACITY` | `100` | Embedding capacity in thousands of tokens per minute |

Provisioning deploys these models (the completion deployment is skipped if it has the same name as the chat deployment). It also passes the following variables to the API and worker containers:

- `AZURE_CONTENT_UNDERSTANDING_ENDPOINT`
- `AZURE_CONTENT_UNDERSTANDING_COMPLETION_MODEL` / `AZURE_CONTENT_UNDERSTANDING_COMPLETION_DEPLOYMENT`
- `AZURE_CONTENT_UNDERSTANDING_EMBEDDING_MODEL` / `AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT`

When the `azure_content_understanding_extractor` starts, it sets the Content Understanding resource defaults. Both the `completion_model` and `prebuilt-analyzer-completion[-mini]` aliases map to the completion deployment, and `embedding_model` and `prebuilt-analyzer-embedding` map to the embedding deployment.

Entries in an executor's `content_understanding_model_mappings` override these defaults. Mappings that point at retired deployments (e.g. `gpt-4.1`, `gpt-4.1-mini`) are ignored, and an empty `content_understanding_endpoint` uses `AZURE_CONTENT_UNDERSTANDING_ENDPOINT`.

If a model deployment already exists with a different SKU or capacity, set the matching `AI_CU_*` variables to its current values before running `azd provision`. Otherwise the deployment is updated to the template values.

> **Note:** Changing the model only adds a new model deployment. Previously deployed models (e.g. `gpt-4.1-mini`, `gpt-4.1`) are not removed from the AI Foundry account.

## Authentication, authorization and enterprise controls

### Microsoft Entra ID

Every API endpoint (except the anonymous `/healthz` and `/readyz` probes) requires a Microsoft Entra
access token for the ContentFlow API, and the web app requires sign-in. The `preprovision` hook
(`infra/scripts/entra_app_registrations.py`) creates or updates, idempotently:

| App registration | Purpose |
|---|---|
| `contentflow-api-<env>` | Exposes the `user_impersonation` scope (`api://<api-client-id>/user_impersonation`) and the app roles below. Its service principal requires role assignment, so only assigned users and workloads can obtain tokens. |
| `contentflow-web-<env>` | Single-page app used by the web UI. Pre-authorized for the API scope (no consent prompt). Its redirect URI is set to the web app origin after provisioning. |

The signed-in deploying user is assigned `ContentFlow.Admin` (override with
`azd env set ENTRA_DEPLOYER_ROLES "ContentFlow.Author,ContentFlow.Operator"`). The hook needs permission
to create app registrations; to use registrations managed elsewhere instead:

```bash
azd env set ENTRA_SETUP false
azd env set ENTRA_API_CLIENT_ID <api-app-client-id>
azd env set ENTRA_WEB_CLIENT_ID <web-spa-client-id>
```

The API validates the token signature (tenant signing keys), issuer, tenant (`tid`), audience, expiry,
scope (delegated tokens) or app role (application tokens), and that the calling client application is
approved (`AUTH_ALLOWED_CLIENT_APP_IDS`: the web app plus `AUTH_ALLOWED_CLIENT_APP_IDS` from the azd
environment). The caller's identity is recorded on pipelines and executions and in audit events.

| App role | Grants |
|---|---|
| `ContentFlow.Reader` | Read pipelines (credentials redacted), the executor catalog, vaults and all executions |
| `ContentFlow.Operator` | Execute approved pipelines; read and cancel **own** executions |
| `ContentFlow.Author` | Create and update pipelines and vaults |
| `ContentFlow.Approver` | Approve the current revision of a pipeline (not one they authored) |
| `ContentFlow.Admin` | Everything, including delete |

Assign roles to users or groups in **Entra ID > Enterprise applications > contentflow-api-&lt;env&gt; >
Users and groups**. For a calling workload (managed identity or service principal), assign an app role
and approve its client id:

```bash
API_SP_ID=$(az ad sp list --filter "appId eq '$(azd env get-value ENTRA_API_CLIENT_ID)'" --query "[0].id" -o tsv)
OPERATOR_ROLE_ID=58e0c369-22f9-450b-8276-0f4bb420d269   # ContentFlow.Operator
az rest --method POST --url "https://graph.microsoft.com/v1.0/servicePrincipals/$API_SP_ID/appRoleAssignedTo" \
  --body "{\"principalId\": \"<workload-sp-object-id>\", \"resourceId\": \"$API_SP_ID\", \"appRoleId\": \"$OPERATOR_ROLE_ID\"}"
azd env set AUTH_ALLOWED_CLIENT_APP_IDS <workload-client-id>
azd provision
```

The workload then requests a token for `api://<api-client-id>/.default`.

### Security and governance settings

| azd environment variable | Default | Description |
|---|---|---|
| `ENTRA_SETUP` | `true` | Create/update app registrations in the `preprovision` hook |
| `ENTRA_TENANT_ID` / `ENTRA_API_CLIENT_ID` / `ENTRA_WEB_CLIENT_ID` | set by the hook | App registration identifiers |
| `AUTH_ALLOWED_CLIENT_APP_IDS` | *(empty)* | Additional approved client applications (comma-separated) |
| `API_ADDITIONAL_CORS_ORIGINS` | *(empty)* | Additional browser origins allowed to call the API (the web app origin is always allowed) |
| `PIPELINE_APPROVAL_REQUIRED` | `true` | Only an approved pipeline revision can be executed |
| `PIPELINE_ALLOW_SELF_APPROVAL` | `false` | Allow authors to approve their own revisions |
| `PIPELINE_AUTHORING_ENABLED` | `true` | Allow pipeline create/update/approve/delete through the API |
| `DEPLOYMENT_PROFILE` | `full` | `full` (API, worker, web, vaults) or `api-only` (execute-only API; deploy with `azd deploy api`) |
| `EXECUTION_RETENTION_DAYS` | `90` | Execution records (Cosmos DB TTL) and result artifacts (blob lifecycle) retention; `0` keeps them |
| `ENABLE_ZONE_REDUNDANCY` | `false` | Zone-redundant Container Apps environment (with a VNet), Cosmos DB, Storage (ZRS) and Container Registry (Premium). See [Zone redundancy](#zone-redundancy); set it before the first deployment. |
| `COSMOS_ZONE_REDUNDANT` | *(follows `ENABLE_ZONE_REDUNDANCY`)* | Cosmos DB zone redundancy override (`true`/`false`) |
| `ZONE_REDUNDANT_MIN_REPLICAS` | `3` | Minimum replicas of the API, web app and worker when zone redundancy is enabled |
| `ENABLE_CONTAINER_APPS_AUTH` | `true` | Container Apps built-in authentication for the API and web app (see [Container Apps authentication](#container-apps-authentication-easyauth)) |
| `ALERT_EMAIL` | *(empty)* | E-mail address for operational alerts |
| `KEY_VAULT_ENABLE_PURGE_PROTECTION` | `true` | Key Vault purge protection |

### Secrets

Executor settings that hold credentials (`api_key`, `*_account_key`, `password`, `sas_token`, ...) must
reference a secret rather than contain it: `${keyvault:<secret-name>}` (resolved from the provisioned Key
Vault with the workload identity) or `${ENV_VAR}`. The API rejects pipelines with literal credentials and
redacts legacy literal values on read. Add secrets with:

```bash
az keyvault secret set --vault-name $(azd env get-value AZURE_KEY_VAULT_NAME) --name search-api-key --value "<value>"
```

### Network and identity

- API: external ingress (browsers call it directly); in `private` mode the whole environment is internal, so
  the API and web app are reachable only from the network. CORS is an explicit allowlist (web origin), without
  credentials, at both the Container Apps ingress and the application. Container Apps authentication rejects
  unauthenticated API requests and requires sign-in for the web app.
- Worker: internal ingress only. Web: external, with its own identity that can only pull images.
- The workload identity has data-plane roles only: Storage Blob/Queue Data Contributor, Cosmos DB data
  contributor, App Configuration Data Reader, Key Vault Secrets User, AcrPull and Azure AI User. It no
  longer has storage `Contributor`, `AcrPush`/`AcrDelete` or `Log Analytics Contributor`. Role assignments
  removed from the template are **not** deleted from existing deployments by `azd provision`; remove them
  with `az role assignment delete`.
- Logs: Container Apps console and system logs reach Log Analytics through an Azure Monitor diagnostic setting
  (`ContainerAppConsoleLogs`, `ContainerAppSystemLogs` tables; Entra-authenticated, so it works when the workspace
  disables local/shared-key authentication); application telemetry and audit events go to Application Insights.
- First deployment: before any image exists the apps are provisioned with a placeholder image, no replicas and no
  health probes; after `azd deploy` publishes the images, the `postdeploy` hook (`finalize_deployment.py`) runs
  `azd provision` once to apply the replica counts and the startup/liveness/readiness probes.
- Durable execution: the API keeps at least one replica, drains in-flight executions for up to 240 s on
  scale-in or revision changes (termination grace period 300 s), and recovers executions whose replica
  disappeared once their lease expires.

## Best Practices

1. **Naming**: Resources use uniqueString() for unique names
2. **Security**: Entra ID authentication and app roles on every API call; managed identities with least privilege
3. **Monitoring**: Log Analytics, Application Insights, audit events and alert rules
4. **Scaling**: Container Apps auto-scale based on HTTP traffic; executions are durable across scale-in
5. **Configuration**: Centralized in App Configuration
6. **Secrets**: Azure Key Vault references (`${keyvault:<name>}`); literal credentials are rejected

## Troubleshooting

### Common Issues and Solutions

#### 1. **Authentication Failed**
```
Error: Not authenticated. Use `azd auth login`
```

**Solution:**
```bash
azd auth login
# Or if you have multiple subscriptions
azd env select
```

---

#### 2. **Insufficient Permissions**
```
Error: The user does not have the required permissions
```

**Solution:** Ensure your Azure account has these roles:
- `Owner` or `Contributor` and `User Access Administrator` on the resource group
- Contact your Azure administrator if needed

---

#### 3. **Deployment Timeout**
```
Error: Deployment failed after 30 minutes
```

**Solution:**
- Check Azure service limits for your region
- Try deploying to a different region:
  ```bash
  azd env set AZURE_LOCATION eastus
  azd provision
  ```

---

#### 4. **Container Registry Issues**
```
Error: Failed to push image to registry
```

**Solution:**
```bash
# Verify authentication
az acr login --name <registry-name>

# Rebuild images
docker system prune -a
azd deploy
```

---

#### 5. **Resource Group Already Exists**
```
Error: Resource group '<name>' already exists
```

**Solution:**
```bash
# Use an existing environment
azd env select

# Or create a new environment
azd env new <new-env-name>
```

---

#### 6. **Private mode: services cannot reach a dependency**
```
Worker logs show: Failed to resolve '<storage-account>.queue.core.windows.net'
or: 403 "Public network access is disabled"
```

**Solution:**
- Check that the name resolves to a private IP **from the network** (jumpbox):
  `Resolve-DnsName <storage-account>.queue.core.windows.net`
- With existing landing-zone DNS zones, make sure every `privatelink.*` zone listed in
  [Private mode](#2️⃣-private-mode-enterprise) exists (some landing zones lack `privatelink.queue.core.windows.net`
  or `privatelink.services.ai.azure.com`) and that the workload VNet is linked to them, or that the hub DNS
  resolver answers for them.
- With `HUB_FIREWALL_PRIVATE_IP`, check the firewall logs for denied egress (see the required egress above).

---

#### 7. **Private mode: image build cannot push to the registry**
```
denied: client with IP '<ip>' is not allowed access
```

**Solution:** azd remote builds (ACR quick tasks) push over the registry's public endpoint. Keep the default
(`ACR_PUBLIC_NETWORK_ACCESS` empty or `Enabled`; access stays Entra-only and the apps pull privately), or, with
`ACR_PUBLIC_NETWORK_ACCESS=Disabled`, build and push the images from a machine inside the network:
```bash
azd env set ACR_PUBLIC_NETWORK_ACCESS Enabled
azd provision && azd deploy
```

---

### Checking Deployment Status

```bash
# Get all resource information
azd env get-values

# Check Container Apps status
az containerapp list --resource-group <resource-group-name> --output table

# View Container App logs
az containerapp logs show \
  --name <app-name> \
  --resource-group <resource-group-name>

# Check Application Insights
az monitor app-insights show \
  --resource-group <resource-group-name> \
  --name <app-insights-name>
```

---

### Debug Mode Deployment

For detailed deployment logs:

```bash
# Verbose provisioning
azd provision --debug

# Verbose deployment
azd deploy --debug
```

---

### View Deployment Logs

```bash
# Last deployment operation logs
az deployment sub show \
  --name <deployment-name> \
  --resource-group <resource-group-name>

# Activity log for resource group
az monitor activity-log list \
  --resource-group <resource-group-name> \
  --max-events 20
```

---

### Validate Bicep Templates

Before deploying, validate infrastructure templates:

```bash
cd infra/bicep
az bicep build --file main.bicep
```

---

## View Deployed Resources

```bash
# Get resource group name
azd env get-value AZURE_RESOURCE_GROUP

# List all resources
az resource list \
  --resource-group <resource-group-name> \
  --output table

# Get service URLs
azd env get-values
```

---

## References

- [Azure AI Landing Zones](https://github.com/Azure/AI-Landing-Zones)
- [Azure Developer CLI Documentation](https://learn.microsoft.com/azure/developer/azure-developer-cli/)
- [Bicep Documentation](https://learn.microsoft.com/azure/azure-resource-manager/bicep/)
- [Container Apps Documentation](https://learn.microsoft.com/azure/container-apps/)
