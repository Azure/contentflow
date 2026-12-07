# ContentFlow Infrastructure

This directory contains all infrastructure as code (IaC) and deployment scripts for ContentFlow on Azure.

## 🚀 Deployment Modes

ContentFlow supports **two deployment configurations** based on your infrastructure requirements:

1. [Basic deployment mode](#1️⃣-basic-mode-default---recommended-for-quick-setup-and-testing)
2. [Azure AI Landing Zone integrated deployment mode](#2️⃣-ai-landing-zone-integrated-mode-enterprise---private)

## Deployment Modes Comparison

| Feature | Basic Mode | AILZ-Integrated Mode |
|---------|-----------|---------------------|
| **Network Access** | 🌐 Public Endpoints | 🔒 Private Endpoints |
| **Internet Exposure** | Direct access | No public internet access |
| **Network Setup** | Does not use VNETs | Uses existing AI LZ VNet |
| **DNS Resolution** | Public DNS | Private DNS Zones |
| **Compliance Ready** |  N/A | ✅ Yes |
| **Enterprise Use** | Development | Production |
| **Cost** | Lower | Slightly higher (Network infra costs added) |
| **Prerequisites** | Azure subscription | Azure subscription + AI LZ |

---

## Prerequisites

Before deploying, ensure you have:

✅ **Azure Subscription** - Active Azure account with sufficient permissions  
✅ **Azure CLI** - `az` command-line tool  
✅ **Azure Developer CLI** - `azd` command-line tool  
✅ **PowerShell>=7.5 or Bash Shell** - `pwsh or bash` command-line tool  
✅ **Git** - For cloning the repository

**For AILZ-Integrated Mode:**
- Access to existing AI Landing Zone infrastructure
- Documentation of VNet and DNS zone resource IDs
- Appropriate permissions in the AI LZ resource group

**Verify tools are installed:**
```shell
az --version
azd --version
```

---

### 1️⃣ Basic Mode (Default - Recommended for quick setup and testing)

**What it does**: Deploys ContentFlow services with public endpoints using Azure Container Apps.

#### Deployment Steps

Minimal setup required:

```bash
# Step 1: Clone repository
git clone https://github.com/Azure/contentflow
cd contentflow

# Step 2: Authenticate
az login
azd auth login

# Step 3: Deploy - Select basic deployment mode when prompted
azd up

```

**That's it!** The deployment will create everything needed.

**Architecture:**
- ✅ Public endpoints for all services
- ✅ No VNet infrastructure created (uses Azure-managed networking)
- ✅ Self-contained environment
- ✅ No external dependencies
- ✅ Simplest setup process

**Best for:**
- Quick proof-of-concepts
- Development and quick testing
- Standalone environments

**What Gets Deployed:**
- Container Apps (API, Worker, Web) with public endpoints
- Public Container Registry
- Storage Account (public access)
- Cosmos DB (public access)
- App Configuration (public)
- Log Analytics & Application Insights
- Managed Identity for service authentication
- No VNet or private networking infrastructure

**Duration:** 10-15 minutes

---

### 2️⃣ AI Landing Zone Integrated Mode (Enterprise - Private)

**What it does**: Deploys ContentFlow services with private endpoints, fully integrated with existing Azure AI Landing Zone infrastructure

#### Deployment Steps

For enterprise AI Landing Zone integration, ContentFlow provides a helper script to automatically gather all required resource IDs.

##### Step 1: Setup Your AI Landing Zone

If you don't already have an AI Landing Zone, set it up using the official Azure AI Landing Zones template:

- **Repository**: [Azure AI Landing Zone on GitHub](https://github.com/Azure/AI-Landing-Zones)
- **Documentation**: Follow the setup instructions in the repository's README
- **Key resources created**:
  - Virtual Network with private subnets
  - Private DNS Zones for all services
  - Jump VM for deploying services from within the VNET
  - Log Analytics & Application Insights (optional to reuse)

##### Step 2: Gather AI LZ Resource IDs

Use the provided helper script to automatically collect all required resource IDs and automatically set azd environment variables:

**If using bash (Recommended - with auto-set):**
```bash
# Navigate to ContentFlow repository
cd contentflow/infra/scripts

# Run the helper script with --auto-set flag to automatically configure azd
./get-ailz-resources.sh --auto-set
```

**If using bash (without auto-set):**
```bash
# Navigate to ContentFlow repository
cd contentflow/infra/scripts

# Run the helper script
./get-ailz-resources.sh

# Then manually configure from the generated file
cd ../.. # Back to contentflow root
source infra/scripts/ailz-resources.env
```

**If using PowerShell:**
```pwsh
# Navigate to ContentFlow repository
cd contentflow\infra\scripts

# Run the helper script
pwsh .\get-ailz-resources.ps
```

**What the script does:**
1. ✅ Checks Azure CLI authentication
2. ✅ Asks for your AI Landing Zone resource group name
3. ✅ Discovers all required resources automatically:
   - Virtual Network ID and Subnet Names
   - Private DNS Zone IDs (blob, queue, cosmos, acr, app config, cognitive services, key vault, container apps environment)
   - JumpBox VM information (if available)
   - Log Analytics Workspace ID (optional)
   - Application Insights ID (optional)
4. ✅ Creates `ailz-resources.env` file with all resource IDs
5. ✅ If using `--auto-set`: Automatically sets all azd environment variables
6. ✅ Shows next deployment steps

**Output:**
The script generates an `ailz-resources.env` file with all resource IDs:

```shell
# Example ailz-resources.env
EXISTING_VNET_RESOURCE_ID="/subscriptions/.../virtualNetworks/my-vnet"
PRIVATE_ENDPOINT_SUBNET_NAME="pe-subnet"
CONTAINER_APPS_SUBNET_NAME="aca-env-subnet"
EXISTING_BLOB_PRIVATE_DNS_ZONE_ID="/subscriptions/.../privateDnsZones/privatelink.blob.core.windows.net"
EXISTING_QUEUE_PRIVATE_DNS_ZONE_ID="/subscriptions/.../privateDnsZones/privatelink.queue.core.windows.net"
EXISTING_COSMOS_PRIVATE_DNS_ZONE_ID="/subscriptions/.../privateDnsZones/privatelink.documents.azure.com"
JUMPBOX_VM_RESOURCE_ID="/subscriptions/.../resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/jumpbox"
JUMPBOX_VM_NAME="jumpbox"
# ... etc
```

#### Step 3: Configure ContentFlow for AILZ Integration

**If you used `--auto-set` flag:**
Your environment variables are already configured! Skip to Step 4.

**If you used the script without `--auto-set`:**
Manually load the resource IDs:

```shell
# Navigate back to project root
cd contentflow

# Authenticate with Azure
azd auth login

# Create new environment
azd env new
# Enter environment name: (e.g., 'prod-ailz')

# Set deployment mode
azd env set DEPLOYMENT_MODE ailz-integrated

# Load and set all resource IDs from the helper script output
source infra/scripts/ailz-resources.env

# Set all required variables (the script output will contain these values)
azd env set EXISTING_VNET_RESOURCE_ID "$EXISTING_VNET_RESOURCE_ID"
azd env set PRIVATE_ENDPOINT_SUBNET_NAME "$PRIVATE_ENDPOINT_SUBNET_NAME"
azd env set CONTAINER_APPS_SUBNET_NAME "$CONTAINER_APPS_SUBNET_NAME"
azd env set EXISTING_BLOB_PRIVATE_DNS_ZONE_ID "$EXISTING_BLOB_PRIVATE_DNS_ZONE_ID"
azd env set EXISTING_COSMOS_PRIVATE_DNS_ZONE_ID "$EXISTING_COSMOS_PRIVATE_DNS_ZONE_ID"
azd env set EXISTING_ACR_PRIVATE_DNS_ZONE_ID "$EXISTING_ACR_PRIVATE_DNS_ZONE_ID"
azd env set EXISTING_APP_CONFIG_PRIVATE_DNS_ZONE_ID "$EXISTING_APP_CONFIG_PRIVATE_DNS_ZONE_ID"
azd env set EXISTING_COGNITIVE_SERVICES_PRIVATE_DNS_ZONE_ID "$EXISTING_COGNITIVE_SERVICES_PRIVATE_DNS_ZONE_ID"
azd env set EXISTING_CONTAINER_APPS_ENV_PRIVATE_DNS_ZONE_ID "$EXISTING_CONTAINER_APPS_ENV_PRIVATE_DNS_ZONE_ID"

# Optional: Set existing Log Analytics and Application Insights IDs
# (ContentFlow will create new ones if not provided)
# azd env set EXISTING_LOG_ANALYTICS_WORKSPACE_ID "$EXISTING_LOG_ANALYTICS_WORKSPACE_ID"
# azd env set EXISTING_APP_INSIGHTS_ID "$EXISTING_APP_INSIGHTS_ID"
```

#### Step 4: Deploy ContentFlow

After configuration, deploy with a single command:

```bash
azd up
```

This will:
1. ✅ Validate all AI LZ parameters
2. ✅ Deploy ContentFlow services with private endpoints
3. ✅ Connect to existing AI LZ VNet
4. ✅ Register private DNS records in existing Private DNS Zones
5. ✅ Create managed identities and role assignments
6. ✅ Output service endpoints (accessible only from within AI LZ VNet)

**Deployment from Local Machine vs JumpBox VM:**
- **Local machine**: Use `azd up` if you have VPN or network access to the AI LZ VNet
- **JumpBox VM**: For secure deployments, use the Jump VM from within the AI LZ (see "Deploying from JumpBox VM" below)


**Architecture:**
- ✅ Private endpoints for all services (no public internet exposure)
- ✅ Integrates with existing AI Landing Zone VNet
- ✅ Uses existing DNS zones for private resolution
- ✅ Centralized logging and monitoring
- ✅ Enterprise security compliance
- ✅ Multi-layer network isolation

**Best for:**
- Enterprise environments with strict security policies
- Compliance-required deployments (HIPAA, SOC 2, etc.)
- Organizations with existing Azure and AI Landing Zone infrastructure
- High-security, air-gapped or restricted networks

**What Gets Deployed:**
- Container Apps with private endpoints
- Container Registry with private endpoints
- Storage Account with private endpoints
- Cosmos DB with private endpoints
- App Configuration with private endpoints
- Log Analytics & Application Insights
- Managed Identity for service authentication

**What Gets Integrated With (from AI LZ):**
- Existing Virtual Network
- Private subnets for endpoints (`pe-subnet`)
- Private subnets for container apps (`aca-env-subnet`)
- Existing Private DNS Zones:
  - Cognitive Services
  - Blob Storage
  - Queue Storage
  - Cosmos DB
  - App Configuration
  - Container Registry
  - Container Apps Environment
  - Key Vault (optional)
- Existing Log Analytics Workspace (optional)
- Existing Application Insights (optional)

> **⚠️ Important Note on Queue Storage DNS Zone**: Some AI Landing Zone deployments may not include the `privatelink.queue.core.windows.net` DNS Zone. The ContentFlow deployment will succeed without it, but the Worker service will not function until this zone is created. If the helper script reports that the Queue Storage DNS Zone is missing, coordinate with your AILZ administrator to create it. See the [troubleshooting section](#troubleshooting) for details.

**Duration:** 10-15 minutes (depends on existing AI LZ setup)

---

#### Step 5: Deploy from JumpBox VM (Recommended for Secure Environments)

For enterprise environments, it's recommended to deploy ContentFlow from within the AI LZ VNet using the JumpBox VM:

**Prerequisites:**
- JumpBox VM retrieved by the helper script (check `ailz-resources.env` for `JUMPBOX_VM_NAME`)
- SSH/RDP access to the JumpBox VM
- Git, Azure CLI, Azure Developer CLI, and required runtime tools installed on JumpBox

**Option A: Deploy from JumpBox via SSH**

```bash
# 1. Connect to JumpBox VM
ssh azureuser@<jumpbox-ip>

# 2. Clone ContentFlow repository
git clone https://github.com/Azure/contentflow.git
cd contentflow

# 3. Authenticate with Azure
az login
azd auth login

# 4. Create azd environment (same as Step 3)
azd env new
azd env set DEPLOYMENT_MODE ailz-integrated

# 5. Set all resource IDs (or load from file if available)
azd env set EXISTING_VNET_RESOURCE_ID "<your-vnet-id>"
# ... (set all required variables)

# 6. Deploy ContentFlow
azd up
```

**Option B: Deploy from JumpBox using Environment File**

If you want to pre-stage the configuration:

```bash
# 1. On your local machine, generate the resource IDs:
cd contentflow/infra/scripts
./get-ailz-resources.sh

# 2. Copy ailz-resources.env to JumpBox:
scp infra/scripts/ailz-resources.env azureuser@<jumpbox-ip>:~/ 

# 3. On JumpBox, clone and configure:
ssh azureuser@<jumpbox-ip>
git clone https://github.com/Azure/contentflow.git
cd contentflow

az login
azd auth login

# Create environment and load resource IDs
azd env new
azd env set DEPLOYMENT_MODE ailz-integrated

source ~/ailz-resources.env
azd env set EXISTING_VNET_RESOURCE_ID "$EXISTING_VNET_RESOURCE_ID"
azd env set PRIVATE_ENDPOINT_SUBNET_NAME "$PRIVATE_ENDPOINT_SUBNET_NAME"
# ... (load all other variables)

# 4. Deploy
azd up
```

**Benefits of JumpBox Deployment:**
- ✅ Deployment originates from within the VNet (no need for public network access)
- ✅ All Container Apps are provisioned with proper VNet integration
- ✅ Better security compliance for restricted networks
- ✅ Reduced exposure of deployment credentials
- ✅ Ideal for air-gapped or highly restricted environments

---


### AILZ-Integrated Mode - Manual Configuration (Alternative)

If you prefer not to use the helper script, you can manually set each parameter:

For enterprise AI Landing Zone integration:

```bash
# Step 1: Gather AI Landing Zone Information
# You'll need the following from your existing AI LZ:
# - Virtual Network Resource ID
# - Private subnet names (pe-subnet, aca-env-subnet)
# - Private DNS Zone Resource IDs for each service

# Step 2: Clone and authenticate
git clone <repo-url>
cd contentflow
azd auth login

# Step 3: Create environment
azd env new
# Enter environment name: (e.g., 'prod-ailz')

# Step 4: Set deployment mode
azd env set DEPLOYMENT_MODE ailz-integrated

# Step 5: Configure AI LZ integration parameters
azd env set EXISTING_VNET_RESOURCE_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Network/virtualNetworks/<vnet-name>

azd env set PRIVATE_ENDPOINT_SUBNET_NAME pe-subnet
azd env set CONTAINER_APPS_SUBNET_NAME aca-env-subnet

# Step 6: Set all required Private DNS Zone IDs
azd env set EXISTING_COGNITIVE_SERVICES_PRIVATE_DNS_ZONE_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Network/privateDnsZones/privatelink.cognitiveservices.azure.com

azd env set EXISTING_BLOB_PRIVATE_DNS_ZONE_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Network/privateDnsZones/privatelink.blob.core.windows.net

azd env set EXISTING_QUEUE_PRIVATE_DNS_ZONE_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Network/privateDnsZones/privatelink.queue.core.windows.net

azd env set EXISTING_COSMOS_PRIVATE_DNS_ZONE_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Network/privateDnsZones/privatelink.documents.azure.com

azd env set EXISTING_APP_CONFIG_PRIVATE_DNS_ZONE_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Network/privateDnsZones/privatelink.azconfig.io

azd env set EXISTING_ACR_PRIVATE_DNS_ZONE_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Network/privateDnsZones/privatelink.azurecr.io

azd env set EXISTING_CONTAINER_APPS_ENV_PRIVATE_DNS_ZONE_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Network/privateDnsZones/privatelink.azurecontainerapps.io

# Optional: Use existing Log Analytics and Application Insights
azd env set EXISTING_LOG_ANALYTICS_WORKSPACE_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.OperationalInsights/workspaces/<la-name>

azd env set EXISTING_APP_INSIGHTS_ID /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Insights/components/<ai-name>

# Step 7: Deploy
azd up
```

**Finding Your AI Landing Zone Resources:**

```bash
# List your AI LZ Virtual Network
az network vnet list --query "[?tags.environment=='ailz']" --output table

# Get resource IDs
az network vnet show --name <vnet-name> --resource-group <rg> --query id
az network private-dns-zone list --resource-group <rg> --output table
```

---

### Automated ACR Placeholder Import (AILZ No-Egress VNets)

In AILZ environments **without internet egress** (no NAT Gateway), Container Apps cannot pull placeholder images from the public Microsoft Container Registry (MCR) during initial provisioning.

**ContentFlow solves this automatically:**

1. **Always creates a new ACR per workload** — maintains Zero Trust / workload isolation (never shares a central ACR)
2. **Enables trusted Azure services** — sets `networkRuleBypassOptions: 'AzureServices'` on the ACR, allowing server-side operations even when the ACR has private endpoints
3. **Automated postprovision hook** — after Bicep provisions infrastructure, automatically imports the placeholder:
   ```bash
   az acr import --name <new-acr> \
     --source mcr.microsoft.com/k8se/quickstart:latest \
     --image placeholder:latest
   ```
4. **Non-blocking design** — Container Apps use the ACA platform-cached image `k8se/quickstart` during provisioning; the import is defensive

**Benefits:**

✅ **Zero Trust compliance** — each workload has its own ACR  
✅ **`azd up` remains one command** — fully automated, no manual steps  
✅ **Works from jumpbox without Docker** — `az acr import` is server-side  
✅ **Non-blocking** — ACA platform caches `k8se/quickstart`, provisioning succeeds even if import fails  
✅ **CI/CD ready** — no human intervention required

**How It Works:**

The `postprovision` hook in [azure.yaml](../azure.yaml) runs [post-provision.sh](scripts/post-provision.sh) after Bicep completes:

```bash
# Conditional import (only in AILZ mode)
if [ "$DEPLOYMENT_MODE" = "ailz-integrated" ]; then
  az acr import \
    --name "$ACR_NAME" \
    --source mcr.microsoft.com/k8se/quickstart:latest \
    --image placeholder:latest
fi
```

- **Basic mode**: Skip import (ACR is public, MCR reachable)
- **AILZ mode**: Import runs server-side via trusted services bypass (no client-side Docker or internet needed)

**Troubleshooting:**

If the import fails (rare), you can manually import from a machine with internet + ACR access:

```bash
# Get ACR name from azd environment
ACR_NAME=$(azd env get-value AZURE_CONTAINER_REGISTRY_NAME)

# Manual import
az acr import --name $ACR_NAME \
  --source mcr.microsoft.com/k8se/quickstart:latest \
  --image placeholder:latest
```

---

## Structure

```
infra/
├── bicep/                     # Bicep infrastructure templates
│   ├── main.bicep             # Main template (subscription-scoped)
│   ├── main.parameters.json   # Parameters file
│   ├── abbreviations.json     # Resource naming conventions
│   └── modules/               # Reusable Bicep modules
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
- **ai-foundry.bicep**: AI Foundry Hub and Project, plus the configurable chat and Content Understanding model deployments (see [AI Model Configuration](#ai-model-configuration))

## Scripts

Scripts are designed to run as azd hooks.

### Hook Execution Order

0. **entra_app_registrations.py preprovision / postprovision** (wired in `azure.yaml`) - Creates or
   updates the Microsoft Entra app registrations before provisioning, and registers the web app origin
   as a sign-in redirect URI afterwards. See [Authentication, authorization and enterprise controls](#authentication-authorization-and-enterprise-controls).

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
   - Builds Docker images locally (requires Docker daemon running on the machine executing `azd`)
   - Pushes to ACR (via public endpoint in `basic` mode, via private endpoint in `ailz-integrated` mode — must be executed from within the AI LZ VNet, e.g. from the JumpBox VM)
   - Updates Container Apps

6. **post-deploy-{service}.sh** - After each service deployment
   - Service-specific post-deployment tasks

7. **post-deploy.sh** - After all services deployed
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
| `ENABLE_ZONE_REDUNDANCY` | `false` | Zone-redundant Cosmos DB, Storage (ZRS) and Container Registry (Premium); the Container Apps environment too in AILZ mode. Confirm against your availability requirement. Converting existing LRS storage requires a separate migration. |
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

- API: external ingress in `basic` mode (browsers call it directly); private in `ailz-integrated` mode.
  CORS is an explicit allowlist (web origin), without credentials, at both the Container Apps ingress and
  the application.
- Worker: internal ingress only. Web: external, with its own identity that can only pull images.
- The workload identity has data-plane roles only: Storage Blob/Queue Data Contributor, Cosmos DB data
  contributor, App Configuration Data Reader, Key Vault Secrets User, AcrPull and Azure AI User. It no
  longer has storage `Contributor`, `AcrPush`/`AcrDelete` or `Log Analytics Contributor`. Role assignments
  removed from the template are **not** deleted from existing deployments by `azd provision`; remove them
  with `az role assignment delete`.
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

#### 6. **Missing Queue Storage Private DNS Zone (AILZ Mode)**
```
Error: LinkedInvalidPropertyId: Property id '' at path 'properties.privateDnsZoneConfigs[0].properties.privateDnsZoneId' is invalid
```
**Or:**
```
Worker logs show: Failed to resolve '<storage-account>.queue.core.windows.net'
```

**Symptoms:**
- Deployment completes successfully but Worker service cannot access Storage Queue
- DNS resolution fails for queue endpoint
- `get-ailz-resources.sh` script reports Queue Storage DNS Zone not found

**Root Cause:**
Azure Storage Account with private endpoints requires **two DNS Zones**:
- ✅ Blob Storage (`privatelink.blob.core.windows.net`) - Usually exists in AILZ
- ❌ Queue Storage (`privatelink.queue.core.windows.net`) - May be missing in some AILZ deployments

**Solution - Request AILZ Administrator to Create DNS Zone:**

1. **Coordinate with AILZ Admin** to create the missing DNS Zone:
   ```bash
   # Create Queue Storage Private DNS Zone
   az network private-dns zone create \
     --resource-group <ailz-resource-group> \
     --name privatelink.queue.core.windows.net
   
   # Link to AILZ VNet
   az network private-dns link vnet create \
     --resource-group <ailz-resource-group> \
     --zone-name privatelink.queue.core.windows.net \
     --name ailz-vnet-link \
     --virtual-network <ailz-vnet-name> \
     --registration-enabled false
   ```

2. **After DNS Zone is created**, re-run configuration and deployment:
   ```bash
   # On JumpBox or local machine
   cd contentflow/infra/scripts
   ./get-ailz-resources.sh --auto-set
   
   # Re-deploy (will create DNS zone group and register A record)
   azd provision --no-prompt
   ```

3. **Verify DNS resolution** from JumpBox:
   ```bash
   nslookup <storage-account-name>.queue.core.windows.net
   # Should resolve to private IP (10.0.0.x)
   ```

**Workaround (Temporary - Reduced Functionality):**
If Queue DNS Zone creation is pending, ContentFlow API and Web will work, but Worker service will not be able to process content until DNS zone is created.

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
