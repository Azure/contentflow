# Architecture

This document describes how ContentFlow is built: its components, the Azure resources it deploys, how requests and
content flow through the system, how executions are made durable, and the design decisions behind it. Use it to
explain the solution to a customer's architecture board or to reason about changes.

## Contents

- [Architecture at a glance](#architecture-at-a-glance)
- [Components](#components)
- [Azure resources](#azure-resources)
- [Request and data flows](#request-and-data-flows)
- [Pipeline engine](#pipeline-engine)
- [Durable execution in the API](#durable-execution-in-the-api)
- [Continuous processing with vaults and the worker](#continuous-processing-with-vaults-and-the-worker)
- [Data model and storage layout](#data-model-and-storage-layout)
- [Identity and access paths](#identity-and-access-paths)
- [Network topologies](#network-topologies)
- [Configuration model](#configuration-model)
- [Observability](#observability)
- [Technology stack](#technology-stack)
- [Repository structure](#repository-structure)
- [Design decisions and trade-offs](#design-decisions-and-trade-offs)

## Architecture at a glance

```mermaid
flowchart LR
    user(["Users<br/>(browser)"])
    workload(["Calling workloads<br/>(app-only tokens)"])

    subgraph aca["Azure Container Apps environment"]
        web["web<br/>React SPA on nginx<br/>EasyAuth sign-in"]
        api["api<br/>FastAPI + durable<br/>execution runner<br/>EasyAuth bearer check"]
        worker["worker<br/>source + processing<br/>processes (internal)"]
    end

    entra["Microsoft Entra ID"]
    cosmos[("Cosmos DB<br/>pipelines, revisions,<br/>executions, vaults")]
    blob[("Blob Storage<br/>content + results")]
    queue[["Storage queue<br/>vault tasks"]]
    kv["Key Vault<br/>pipeline secrets"]
    appcs["App Configuration"]
    aif["AI Foundry<br/>chat, Content Understanding,<br/>embedding deployments"]
    mon["Application Insights<br/>Log Analytics"]

    user -- "HTTPS + MSAL token" --> web
    web -- "REST + SSE (Bearer)" --> api
    workload -- "REST (Bearer)" --> api
    user & workload -. "tokens" .-> entra
    api --> cosmos
    api --> blob
    worker --> cosmos
    worker <--> queue
    worker --> blob
    api & worker --> kv
    api & worker --> appcs
    api & worker --> aif
    api & worker & web -.-> mon
```

ContentFlow has three deployable services built on one Python library:

- **`contentflow-lib`** turns a YAML pipeline into a [Microsoft Agent Framework](https://github.com/microsoft/agent-framework)
  workflow of *executors* (extract, analyse, transform, output…) and runs it.
- **`contentflow-api`** manages pipelines, governs them (revisions, approval) and runs them **on demand** through a
  durable, Cosmos DB–backed execution runner.
- **`contentflow-worker`** runs pipelines **continuously** for *vaults*: it discovers new content in a source and
  processes it through a Storage queue.
- **`contentflow-web`** is the browser UI for building pipelines, approving, executing and monitoring them.

> [!NOTE]
> The diagram in [`assets/diagram/ContentFlow Diagram - Overall.png`](../assets/diagram/) is a conceptual overview.
> It shows every request flowing API → queue → worker and includes services that are not deployed by the template
> (Event Grid trigger, AI Search, Translator). The flows in this document reflect the current code.

## Components

| Component | Path | Runtime | Responsibility |
|---|---|---|---|
| Core library | [`contentflow-lib/`](../contentflow-lib/) | Python 3.12+, Agent Framework 1.26 | Pipeline factory (YAML → workflow), 37 catalogued executors, `Content` model, secret resolution and redaction, condition evaluator, connectors |
| API | [`contentflow-api/`](../contentflow-api/) | FastAPI on Uvicorn, port 8090 | Entra token validation and roles; pipelines with revisions and approval; executor catalog; vaults; durable execution runner; execution status, events (SSE) and result artifacts; health |
| Worker | [`contentflow-worker/`](../contentflow-worker/) | Python multiprocessing, health API on port 8099 | Source workers crawl vault inputs on a schedule and enqueue batches; processing workers dequeue and run the pipeline |
| Web | [`contentflow-web/`](../contentflow-web/) | React 19, Vite 8, Tailwind 4, React Flow (`@xyflow/react`), served by nginx on port 8080 | Pipeline builder (canvas + YAML), templates, executions, vaults; MSAL sign-in; runtime `/config.js` |
| Infrastructure | [`infra/`](../infra/) | Bicep or Terraform + Azure Developer CLI hooks (Python) | Two deployment modes (`basic`, `private`), Entra app registrations, least-privilege RBAC, private networking, zone redundancy |

Each service has its own Dockerfile and is deployed as a separate Container App. The API and worker images include
the library (`pip install` of `contentflow-lib` at build time), so a library change ships when the API and worker
images are rebuilt (`azd deploy`).

## Azure resources

All resources are created in one resource group by [`infra/bicep/main.bicep`](../infra/bicep/main.bicep) or the
equivalent Terraform in [`infra/terraform`](../infra/terraform/). Names use a deterministic token, shown as `<token>`
below (Bicep: `uniqueString(resourceGroup, environmentName, location)`; Terraform: a hash of the subscription, environment
name and location).

| Resource | Name | Purpose | Notes |
|---|---|---|---|
| User-assigned managed identity | `id-<token>` | Identity of the API and worker | Data-plane roles only (see [Security](04-security.md#managed-identities-and-rbac)) |
| User-assigned managed identity | `id-web-<token>` | Identity of the web app | `AcrPull` only |
| Container Apps environment | `cae-<token>` | Hosts the apps | Consumption workload profile; external (basic) or internal (private); optional zone redundancy |
| Container App `api` | `api-<token>` | REST API + execution runner | 2 vCPU / 4 GiB; external ingress; min 1 replica (3 with ZR); 300 s termination grace |
| Container App `worker` | `worker-<token>` | Vault processing | 2 vCPU / 4 GiB; **internal** ingress; `full` profile only |
| Container App `web` | `web-<token>` | Web UI | 1 vCPU / 2 GiB; external ingress; `full` profile only |
| Container Registry | `cr<token>` | Images (built remotely by ACR Tasks) | Standard; Premium in private mode or with ZR; admin user and anonymous pull disabled |
| Cosmos DB (NoSQL, serverless) | `cosmos-<token>` | Pipelines, revisions, executions, vaults, catalog | Entra-only (local auth disabled); continuous 7-day backup; 7 containers |
| Storage account (StorageV2) | `st<token>` | Content (`content` container), result artifacts, worker queue | Shared key disabled; LRS or ZRS; blob soft delete 7 days; lifecycle rule for execution artifacts |
| App Configuration (Standard) | `appcs-<token>` | Central settings (`contentflow.*` keys, basic mode) | Pass-through ARM authentication |
| Key Vault (Standard) | `kv-<token>` | Secrets referenced by pipelines (`${keyvault:<name>}`) | RBAC, soft delete 90 days, purge protection (configurable), audit logs |
| AI Foundry account + project | `aif<token>…` / `contentflow-project` | Azure OpenAI and Content Understanding endpoints | Local auth disabled; chat, CU completion and CU embedding deployments |
| Log Analytics workspace | `log-<token>` | Logs | Or an existing workspace |
| Application Insights | `appi-<token>` | Telemetry, audit events | Or an existing component |
| Scheduled query alerts (4) + action group | `contentflow-<token>-*` | Operational alerts | E-mail when `ALERT_EMAIL` is set |

Private mode adds the network resources described in [Network topologies](#network-topologies). The full parameter
list is in the [Configuration reference](12-configuration-reference.md#azd-environment-variables-deployment).

## Request and data flows

### On-demand execution (API)

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (web or workload)
    participant EA as Container Apps auth
    participant API as API (FastAPI)
    participant DB as Cosmos DB
    participant R as Execution runner (any API replica)
    participant S as Blob Storage / AI / Key Vault

    C->>EA: POST /api/pipelines/{id}/execute (Bearer token)
    EA->>API: token valid for API audience + approved client
    API->>API: validate token, role (Operator), inputs, Idempotency-Key
    API->>DB: create execution (status pending, approved revision snapshot)
    API-->>C: 202 Accepted + Location + Retry-After
    loop poll every 2 s
        R->>DB: claim a pending execution (lease 60 s, fenced)
    end
    R->>S: run workflow (resolve ${keyvault:…}, read content, call AI, write outputs)
    R->>DB: heartbeat lease, append bounded events
    R->>S: write executions/<id>/result.json (no overwrite)
    R->>DB: completed + outputs + result artifact (atomic, owner-fenced)
    C->>API: GET /api/pipelines/executions/{id} (or SSE events)
    API-->>C: status, outputs, result_artifact
```

Key properties:

- **The request thread never runs the pipeline.** The API records the job and returns `202 Accepted`; any API replica's
  runner claims it. A client that disconnects doesn't stop the work.
- **The approved snapshot runs.** When `PIPELINE_APPROVAL_REQUIRED=true` (the default), the execution copies the
  approved revision's YAML at submission. Later edits create new draft revisions and don't affect queued work.
- **Inputs are explicit.** `inputs.content` (blob references, allowlisted containers only) becomes the workflow input;
  `inputs.parameters` fill `${inputs.<name>}` placeholders declared by the pipeline; `${execution.id}` scopes outputs.

Details: [API reference — Executions](09-api-reference.md#executions).

### Continuous processing (vaults)

```mermaid
sequenceDiagram
    autonumber
    participant U as User (web)
    participant API as API
    participant DB as Cosmos DB
    participant SW as Source worker
    participant Q as Storage queue
    participant PW as Processing worker
    participant S as Sources / outputs

    U->>API: create vault bound to a pipeline
    API->>DB: vault (enabled)
    U->>S: add documents under the watched container/prefix (Azure tools or upstream systems)
    loop every polling interval
        SW->>DB: enabled vaults → pipelines, lock, checkpoint
        SW->>S: crawl with the pipeline's input executor (since checkpoint)
        SW->>DB: vault_executions record (pending, discovered items)
        SW->>Q: one task message per batch
    end
    PW->>Q: receive task
    PW->>DB: pipeline YAML
    PW->>S: run processing executors, write outputs
    PW->>DB: vault execution completed / failed
    PW->>Q: delete message
```

The worker runs the pipeline's **approved** revision (the same rule as the API) and skips disabled or unapproved
pipelines; processing workers skip the input executor, which already ran in the source worker. See
[Worker and vaults](10-worker-and-vaults.md) for locks, checkpoints, retries and tuning, and
[Security](04-security.md#governance-across-hosts-and-configuration) for the governance rules.

### Web UI

The SPA is static files served by nginx. At container start, `/config.js` is rendered from environment variables
(`API_BASE_URL`, `AUTH_ENABLED`, `ENTRA_TENANT_ID`, `ENTRA_CLIENT_ID`, `ENTRA_API_SCOPE`) together with a
Content-Security-Policy that limits `connect-src` to the API and Entra. Container Apps authentication requires sign-in
before any file is served; inside the app, MSAL acquires an access token for the API scope (authorization code with
PKCE) and attaches it to every API call, including the SSE event stream (a `fetch`-based stream, not `EventSource`,
so the token is sent as a header). See the [Web UI guide](05-web-ui-guide.md).

## Pipeline engine

```mermaid
flowchart LR
    yaml["Pipeline YAML<br/>pipeline: / pipelines:"] --> factory["PipelineFactory<br/>validate against<br/>executor_catalog.yaml"]
    factory --> resolve["Resolve settings<br/>${ENV}, ${keyvault:name}"]
    resolve --> build["Agent Framework<br/>WorkflowBuilder<br/>(sequence or edges)"]
    build --> run["execute / execute_stream<br/>Content items flow<br/>executor → executor"]
    run --> events["Events: started,<br/>completed, failed,<br/>executor output"]
```

- **Executors** are Python classes registered in [`executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml)
  (id, module, class, settings schema, UI metadata, version). The factory instantiates them by `type`, validates
  settings against the schema and applies defaults.
- **`Content`** is the unit of work: an identifier (`canonical_id`, source, path…), a `data` dictionary that executors
  read and enrich (`data.pdf_output.text`, `data.chunks`, `data.summary`…), `summary_data` counters and
  `executor_logs`.
- **Ordering** is either a linear `execution_sequence` or explicit `edges` (sequential, parallel fan-out, join with
  `fan_in_aggregator`, and conditional edges that route each item to the first matching target or a default).
  Steps can also filter items with their own `condition` setting, and disabled steps are bypassed.
- **Base classes:** `BaseExecutor` (whole batch), `ParallelExecutor` (per item with `max_concurrent` and timeouts),
  `InputExecutor` (discovery with `crawl()` for vaults).
- **AI executors** use Agent Framework chat agents against Azure OpenAI with Entra authentication; the deployment
  defaults to `AZURE_OPENAI_DEPLOYMENT_NAME` so pipelines don't hard-code models.

Authoring details: [Pipeline authoring](06-pipeline-authoring.md); executor details: [Executor reference](07-executor-reference.md);
extension: [Custom executors](08-custom-executors.md).

## Durable execution in the API

On-demand executions must survive restarts, scale-in and deployments. The runner in
[`execution_runner.py`](../contentflow-api/app/services/execution_runner.py) uses Cosmos DB documents as jobs:

| Mechanism | How it works | Setting (default) |
|---|---|---|
| Claim | A replica patches a `pending` record to `running` with its owner id and a lease expiry, using a filter predicate so only one replica wins | `EXECUTION_POLL_INTERVAL_SECONDS` (2) |
| Lease and heartbeat | The owner renews the lease while it works; every state change is fenced on the owner | `EXECUTION_LEASE_SECONDS` (60) |
| Concurrency | Executions run concurrently per replica | `EXECUTION_RUNNER_CONCURRENCY` (4) |
| Graceful drain | On `SIGTERM` the replica stops claiming, lets running work finish, then releases unfinished executions back to `pending` | `EXECUTION_DRAIN_SECONDS` (240); container grace period 300 s |
| Recovery | Executions whose lease expired (replica lost) are reclaimed by another replica | `EXECUTION_MAX_ATTEMPTS` (3), then `failed` (`abandoned` audit event) |
| Cancellation | `POST …/cancel` sets a flag; the owner observes it on its next heartbeat, on any replica | — |
| Result artifact | `executions/<id>/result.json` is written with overwrite disabled; URL, ETag, version and SHA-256 are stored with the terminal status in one fenced update; a replay adopts the existing artifact | `EXECUTION_RESULT_PREFIX` (`executions`) |
| Idempotency | `Idempotency-Key` + request hash maps a retry to the same execution; a different body with the same key is `409` | — |
| Bounded events | Up to 300 events of 16 KiB each are kept on the record; large outputs go to the artifact | `EXECUTION_MAX_EVENTS`, `EXECUTION_EVENT_MAX_BYTES`, `EXECUTION_INLINE_RESULT_MAX_BYTES` (256 KiB) |

Ownership transitions are visible as `execution_started`, `execution_released` and `execution_recovered` events and as
audit events. This design avoids an extra queue or orchestrator for on-demand work, keeps executions observable in one
place, and scales with API replicas. The trade-off is that very long executions occupy API capacity; size
`EXECUTION_RUNNER_CONCURRENCY` and replicas accordingly, or use vaults for bulk processing.

## Continuous processing with vaults and the worker

A **vault** binds a pipeline (whose first executor is an input executor such as `azure_blob_input_discovery`) to a
source. The worker container runs two kinds of processes in every replica:

- **Source workers** (`NUM_SOURCE_WORKERS`, 2 by default) poll enabled vaults, take a Cosmos DB lock per pipeline,
  crawl from the last checkpoint and send one queue message per discovered batch.
- **Processing workers** (`NUM_PROCESSING_WORKERS`, 4 by default) receive messages, run the pipeline's processing
  executors and record the result in `vault_executions`.

The queue decouples discovery from processing so processing capacity scales independently: the worker app has a KEDA
`azure-queue` scale rule (authenticated with the workload identity) that adds a replica for every
`WORKER_QUEUE_LENGTH_PER_REPLICA` (20) queued tasks, up to `WORKER_MAX_REPLICAS` (5). See [Worker and vaults](10-worker-and-vaults.md#scaling-and-tuning) for sizing and the known limits of
the current retry logic.

## Data model and storage layout

**Cosmos DB** (database `contentflow`, all containers partitioned on `/id`):

| Container | Contents | Retention |
|---|---|---|
| `executor_catalog` | Executor definitions synchronised from `executor_catalog.yaml` at API start (upserted when an executor's `version` changes) | — |
| `pipelines` | Pipeline documents: current YAML, revision number, approval state, approved YAML snapshot, author and approver | — |
| `pipeline_executions` | Execution jobs: status, owner/lease, attempts, request hash, inputs, bounded events, outputs, result artifact | TTL = `EXECUTION_RETENTION_DAYS` (90) |
| `vaults` | Vault definitions (pipeline binding, enabled flag, metadata) | — |
| `vault_executions` | Per-batch vault processing records | TTL = `EXECUTION_RETENTION_DAYS` (90) |
| `vault_exec_locks` | Source worker locks | Per-item TTL (container default `-1`): a lock expires on its own `ttl` |
| `vault_crawl_checkpoints` | Last crawl time per pipeline | — |

**Blob Storage** (container `content`):

| Path | Written by | Retention |
|---|---|---|
| `<your input paths>` | Users and upstream systems (Azure CLI, Storage Explorer, integrations) | Your policy |
| `executions/<execution-id>/result.json` | API runner (immutable) | Lifecycle rule deletes after `EXECUTION_RETENTION_DAYS` |
| Paths configured in output executors (for example `azure_blob_output` with `path_template: "runs/${execution.id}/"`) | Pipelines | Your policy |

**Storage queue** `contentflow-execution-requests` carries vault processing tasks (one message per batch).

## Identity and access paths

| From | To | Identity | Authorization |
|---|---|---|---|
| Browser | Web app | User (Entra sign-in through Container Apps authentication) | Assigned user of the web enterprise app (if configured) |
| Web SPA | API | User, delegated token for `api://<api-client-id>/user_impersonation` | Platform: valid token from an approved client; app: scope + app role |
| Workload | API | Service principal or managed identity, app-only token for `api://<api-client-id>/.default` | App role + client in `AUTH_ALLOWED_CLIENT_APP_IDS` |
| API, worker | Cosmos DB, Storage, Key Vault, App Configuration, AI Foundry | `id-<token>` (managed identity) | Data-plane roles |
| Container Apps | Container Registry | `id-<token>`, `id-web-<token>` | `AcrPull` |
| Deployer | Everything | Your account | Owner (or Contributor + User Access Administrator); data roles granted by the template for setup |

No component uses keys or connection strings: Cosmos DB and Storage have local authentication disabled, AI Foundry
uses Entra only, and pipeline credentials for external systems are Key Vault references. Details:
[Security](04-security.md).

## Network topologies

### Basic mode

All services have public endpoints protected by Entra ID and RBAC. The Container Apps environment is external; the
worker has internal-only ingress. With zone redundancy enabled, a virtual network is created for the environment
(zone-redundant environments require VNet integration) but the environment stays external.

### Private mode

```mermaid
flowchart LR
    subgraph hub["Hub VNet — created (10.10.0.0/22) or existing landing-zone hub"]
        bastion["Azure Bastion"]
        jump["Windows jumpbox<br/>(NAT gateway egress)"]
        fw["Firewall / VPN / ER gateway<br/>(existing hub)"]
    end
    subgraph spoke["Workload VNet — created (10.20.0.0/22) or existing"]
        subgraph acas["snet-container-apps (/23, delegated)"]
            env["Internal Container Apps environment<br/>api · web · worker"]
        end
        subgraph pes["snet-private-endpoints (/24)"]
            pe1["Storage blob + queue"]
            pe2["Cosmos DB"]
            pe3["App Configuration"]
            pe4["Key Vault"]
            pe5["Container Registry"]
            pe6["AI Foundry"]
        end
    end
    dns["Private DNS zones<br/>privatelink.* + environment domain<br/>(created or existing)"]
    hub <-- "peering" --> spoke
    dns -. "linked" .- hub
    dns -. "linked" .- spoke
    env --> pes
```

- Every PaaS dependency has a private endpoint and public network access disabled. The Container Registry keeps an
  Entra-only public endpoint so azd's remote image builds can push (apps pull privately); it can be fully private
  (`ACR_PUBLIC_NETWORK_ACCESS=Disabled`) if images are pushed from inside the network.
- The Container Apps environment is internal; a private DNS zone for its default domain maps `*.<domain>` to the
  environment's internal IP.
- The hub is **created** (VNet, Azure Bastion, Windows Server jumpbox without public IP, NAT gateway for its egress)
  or an **existing Azure Landing Zone hub** is reused (peering, optional gateway transit, central private DNS zones,
  optional `0.0.0.0/0` route to the hub firewall).

Step-by-step options: [Deployment guide — Private mode](03-deployment-guide.md#private-mode).

## Configuration model

Deployment-time settings are azd environment variables mapped to Bicep parameters
([`main.parameters.json`](../infra/bicep/main.parameters.json)) or Terraform variables
([`main.tfvars.json`](../infra/terraform/main.tfvars.json)). The template turns them into container environment variables in
both modes. In basic mode the same values are also written to App Configuration (`contentflow.common.*`,
`contentflow.api.*`, `contentflow.worker.*`); App Configuration values take precedence over environment variables, so
operators can change them without a new revision. In private mode Azure Resource Manager can't write to the private
App Configuration store from outside the network, so environment variables are the source of truth. See the
[Configuration reference](12-configuration-reference.md#how-configuration-flows).

## Observability

| Signal | Where | Use |
|---|---|---|
| Request, dependency, exception telemetry | Application Insights (`AppRequests`, `AppDependencies`, `AppExceptions`) | Latency, failures, AI and storage calls |
| Application logs and audit events | Application Insights (`AppTraces`, `Properties.audit_action`) | Who did what; execution lifecycle |
| Container console and system logs | Log Analytics (`ContainerAppConsoleLogs`, `ContainerAppSystemLogs`) via an Azure Monitor diagnostic setting | Startup, crashes, image pulls, probes |
| Execution records and events | Cosmos DB, API (`GET /api/pipelines/executions/{id}`, SSE) | Per-execution troubleshooting |
| Alerts | Scheduled query rules | Failed/abandoned executions, recoveries, API 5xx, authentication-failure spikes |

Queries and runbooks: [Operations](11-operations.md).

## Technology stack

| Layer | Technologies |
|---|---|
| Orchestration | Microsoft Agent Framework 1.26 (workflows, executors, chat agents) |
| Backend | Python 3.12+ (images use 3.13), FastAPI, Uvicorn, Pydantic 2, PyJWT, azure-identity, azure-cosmos, azure-storage-blob/queue, azure-keyvault-secrets, azure-appconfiguration-provider, OpenTelemetry / Azure Monitor |
| Document processing | PyMuPDF, python-docx, python-pptx, openpyxl, Azure AI Document Intelligence, Azure Content Understanding, Playwright (web scraping) |
| Frontend | React 19, TypeScript 6, Vite 8, Tailwind CSS 4, shadcn/ui + Radix, React Flow (`@xyflow/react` 13), TanStack Query, Monaco editor, MSAL React |
| Infrastructure | Bicep with Azure Verified Modules or Terraform (azurerm, azapi), Azure Developer CLI, Container Apps, Cosmos DB serverless, Storage, Key Vault, App Configuration, AI Foundry, Application Insights |
| Delivery | Azure Developer CLI (`azd`) with ACR Tasks remote builds; tests and dependency audits run locally ([Local development](13-local-development.md#tests)) |

## Repository structure

```text
contentflow/
├── azure.yaml                 # azd services (api, worker, web; remote builds) and hooks
├── contentflow-lib/           # Core library: pipeline engine, executors, catalog, samples, tests
│   ├── contentflow/{pipeline,executors,models,connectors,utils}
│   ├── executor_catalog.yaml  # Executor registry (what the API and UI offer)
│   └── samples/               # Runnable pipelines (NN-*) and sample assets (99-assets)
├── contentflow-api/           # FastAPI service: app/{core,routers,services,models,database}, tests
├── contentflow-worker/        # Worker engine: app/{engine,queue_client,worker/*}
├── contentflow-web/           # React app: src/{pages,components,lib,data}, docker/ (nginx, runtime config)
├── infra/
│   ├── bicep/                 # main.bicep, main.parameters.json, modules/ (incl. network/)
│   ├── terraform/             # main.tf, network.tf, apps.tf, main.tfvars.json, modules/
│   └── scripts/               # azd hooks: deployment_prereqs.py, entra_app_registrations.py, finalize_deployment.py
├── docs/                      # This documentation
└── .github/                   # Copilot agent and skill for custom executors
```

## Design decisions and trade-offs

| Decision | Rationale | Trade-off |
|---|---|---|
| Declarative YAML pipelines over a shared executor catalog | Business logic is configuration; the same definition runs in the API, the worker, the UI and locally; the catalog drives UI forms and validation | Complex logic needs a custom executor |
| Microsoft Agent Framework as the workflow engine | Typed executors, parallel and conditional edges, fan-in, event streaming, first-class LLM agents | Pipeline semantics follow the framework's superstep model |
| Durable runner in the API on Cosmos DB leases | No extra orchestrator for on-demand work; executions survive restarts and deployments; one record per execution for status, events and audit | Long executions consume API capacity; scaling is per API replica |
| Queue-based worker for vaults | Decouples discovery from processing; processing scales independently on queue length | A second host that must apply the same governance rules ([Security](04-security.md#governance-across-hosts-and-configuration)) |
| Entra ID everywhere, app roles in the token | No secrets to distribute; roles managed in Entra; works for users and workloads | Each customer tenant needs app registrations (automated by the hook) |
| Container Apps authentication in addition to in-app validation | Defense in depth; unauthenticated traffic never reaches the app | Two places to configure allowed clients (both driven by the same azd variables) |
| Pipeline revisions with approval and separation of duties | Change control for production pipelines | One extra step after every change |
| Secrets as Key Vault references, never literals | Definitions can be exported and reviewed safely | External systems need a Key Vault secret |
| Two deployment modes from one template | Fast evaluation (basic) and enterprise networking (private) without forking | Private mode needs network planning (address space, DNS, egress) |
| Serverless Cosmos DB, Consumption Container Apps | Low idle cost; scale with demand | Serverless throughput limits for very high-volume workloads; plan provisioned throughput if needed |
