# Worker and vaults

This document explains how ContentFlow processes content continuously through **vaults** and the **worker**
service. It covers the worker's process model, how content is discovered and queued, the queue message model,
locks and crawl checkpoints, the worker's health API, the vault lifecycle, and how to scale, tune and recover the
worker. Everything here has been checked against [`contentflow-worker/`](../contentflow-worker/) and the vault routes
and services in [`contentflow-api/`](../contentflow-api/).

## Contents

- [Two ways to run a pipeline](#two-ways-to-run-a-pipeline)
- [Worker architecture](#worker-architecture)
- [Source workers: discovery, locks and checkpoints](#source-workers-discovery-locks-and-checkpoints)
- [Queue message model](#queue-message-model)
- [Processing workers](#processing-workers)
- [Data stores](#data-stores)
- [Worker health API](#worker-health-api)
- [Vault concept and lifecycle](#vault-concept-and-lifecycle)
- [Scaling and tuning](#scaling-and-tuning)
- [Failure handling](#failure-handling)
- [Related documents](#related-documents)

## Two ways to run a pipeline

ContentFlow runs pipelines in two ways that use the same library ([`contentflow-lib`](../contentflow-lib/)) but
differ in trigger, governance and runtime:

| | **API execution** (on demand) | **Vault processing** (continuous) |
|---|---|---|
| Trigger | `POST /api/pipelines/{id}/execute` from a user or workload | A source worker polls the vault's input executor on a schedule |
| Input | `inputs.content` and `inputs.parameters` from the caller | Content discovered by the pipeline's first input executor (for example `azure_blob_input_discovery`) |
| Where it runs | The durable execution runner inside the API replicas | Worker container app: source and processing worker processes |
| Work distribution | Cosmos DB job records with leases | Azure Storage queue `contentflow-execution-requests` |
| Definition executed | The **approved** revision snapshot (`approved_yaml`) when approval is required | The pipeline's **current** `yaml` |
| Placeholders | `${inputs.*}`, `${execution.id}` and `${execution.pipeline_id}` are filled in | Not filled in. Only `${ENV_VAR}` and `${keyvault:<name>}` settings are resolved. |
| Records | `pipeline_executions` container | `vault_executions` container |
| Result | `outputs` plus an immutable `executions/<id>/result.json` artifact | Output executors in the pipeline (for example `azure_blob_output`, `ai_search_index_output`); identifiers or full output on the vault execution record |
| API | [Executions](09-api-reference.md#executions) | [Vaults](09-api-reference.md#vaults) |
| Deployed with | Both deployment profiles | Deployment profile `full` only |

> [!IMPORTANT]
> **Governance.** The worker reads the pipeline's current `yaml`, not the approved snapshot, and it doesn't check
> the pipeline's `enabled` flag (only the vault's). The approval workflow and separation of duties govern
> API executions. A saved change to a pipeline that a vault uses takes effect for the next task the worker
> processes. Treat `ContentFlow.Author` on vault pipelines as a production-change permission, disable or
> delete vaults you don't need, or deploy with `DEPLOYMENT_PROFILE=api-only` when continuous processing isn't
> required. See the [Security model](04-security.md).

## Worker architecture

```mermaid
flowchart LR
    subgraph worker["Worker container app (each replica)"]
        main["main process<br/>WorkerEngine + health API :8099"]
        sw["Source workers<br/>(NUM_SOURCE_WORKERS processes)"]
        pw["Processing workers<br/>(NUM_PROCESSING_WORKERS processes)"]
        main -- spawns and restarts --> sw
        main -- spawns and restarts --> pw
    end
    vaults[("Cosmos DB<br/>vaults, pipelines")]
    locks[("Cosmos DB<br/>vault_exec_locks<br/>vault_crawl_checkpoints")]
    vexec[("Cosmos DB<br/>vault_executions")]
    q[["Storage queue<br/>contentflow-execution-requests"]]
    src[("Content sources<br/>Blob Storage, web, …")]
    out[("Outputs<br/>Blob, AI Search, …")]

    sw -- enabled vaults and pipelines --> vaults
    sw -- lock and checkpoint --> locks
    sw -- crawl --> src
    sw -- pending record --> vexec
    sw -- ContentProcessingTask --> q
    pw -- receive / delete --> q
    pw -- pipeline yaml --> vaults
    pw -- status and output --> vexec
    pw -- executors --> out
```

The worker ([`main.py`](../contentflow-worker/main.py) and [`app/engine.py`](../contentflow-worker/app/engine.py)) is a
multi-process Python service:

1. **Startup validation** ([`app/startup.py`](../contentflow-worker/app/startup.py)). The worker checks the required settings
   (`COSMOS_DB_ENDPOINT`, `COSMOS_DB_NAME`, `STORAGE_ACCOUNT_WORKER_QUEUE_URL`, `STORAGE_WORKER_QUEUE_NAME` and
   `BLOB_STORAGE_ACCOUNT_NAME`), Cosmos DB connectivity, the existence of the five Cosmos DB containers it uses,
   and queue connectivity. It exits with code 1 if any check fails, and at least one worker type must have a
   count greater than zero.
2. **Health API.** When `API_ENABLED=true`, a FastAPI app runs in a background thread on `API_HOST:API_PORT` (`0.0.0.0:8099`).
3. **Worker processes.** The `WorkerEngine` starts `NUM_PROCESSING_WORKERS` content processing processes and
   `NUM_SOURCE_WORKERS` source processes with `multiprocessing`. Each process creates its own Azure clients
   with the same credential chain (Azure CLI, then environment, then managed identity using `AZURE_CLIENT_ID`).
4. **Supervision.** Every 30 seconds the engine restarts any worker process that has died.
5. **Shutdown.** `SIGTERM` or `SIGINT` sets a shared stop event. Each process finishes its current step, and the
   engine waits up to 30 seconds per process before it terminates it. The container's termination grace period is 120 seconds.

| Setting | Code default | Deployed (Bicep / image) |
|---|---|---|
| `NUM_PROCESSING_WORKERS` | `0` | `4` |
| `NUM_SOURCE_WORKERS` | `1` | `2` |

> [!NOTE]
> The code default for `NUM_PROCESSING_WORKERS` is `0`, which means no processing. The container image
> (`ENV NUM_PROCESSING_WORKERS=4`) and the Bicep template set it to 4. Set it explicitly when you run the worker locally.

## Source workers: discovery, locks and checkpoints

Each source worker process ([`app/worker/source_worker.py`](../contentflow-worker/app/worker/source_worker.py)) runs a
scheduling loop every `SCHEDULER_SLEEP_INTERVAL_SECONDS` (5 s):

1. **Refresh the schedule.** It queries `vaults` for enabled vaults
   (`SELECT DISTINCT c.id, c.pipeline_id FROM c WHERE c.enabled = true`). A newly seen pipeline is scheduled
   for immediate execution. Pipelines whose vaults were disabled or deleted are dropped.
2. **Find the input executor.** It parses the pipeline's current `yaml` and takes the **first** executor whose
   catalog category is `input`, for example `azure_blob_input_discovery` or `web_scraper`.
3. **Polling interval.** The interval comes from the input executor's `polling_interval_seconds` setting. If that's
   missing, `DEFAULT_POLLING_INTERVAL_SECONDS` is used: 300 in code, 60 in deployed environments.
4. **Acquire the lock** (see below). If another process holds it, the pipeline is retried on the next loop iteration.
5. **Crawl from the checkpoint.** It calls the input executor's `crawl(checkpoint_timestamp=…)`, which yields
   batches of content (sized by the executor's `batch_size`, capped by `max_results`).
6. **Queue each batch.** For each non-empty batch it creates a `pending` record in `vault_executions` (with the
   discovered content) and sends **one** `ContentProcessingTask` message for the whole batch.
7. **Record the outcome.** When the input executor signals the end of the crawl (an empty final batch), the worker
   writes a `completed` record with `status_message: "No content discovered during execution"`.
   `azure_blob_input_discovery` sends this signal at the end of **every** crawl, including crawls that queued content,
   so treat these records as "crawl finished" markers. If the crawl raises an error, the worker writes a `failed` record.
8. **Save the checkpoint** (the time the crawl started), release the lock, and schedule the next run at *crawl start + interval*.

### Locks

The lock prevents two source worker processes, on any replica, from crawling the same pipeline at once.

| Property | Value |
|---|---|
| Container | `vault_exec_locks` (`COSMOS_DB_CONTAINER_VAULT_EXECUTION_LOCKS`) |
| Document ID | `pipeline_<pipeline_id>_lock` |
| Acquire | `create_item`. It fails if the document exists. |
| Stale lock | A lock older than `LOCK_TTL_SECONDS` (300 s) is deleted and re-acquired by the next worker. The document also carries a `ttl` field, but the container has no default TTL configured, so expiry depends on this age check. |
| Release | Deleted by the owning process after the crawl, but only if its `worker_id` still matches |

A lock is held only during discovery and queueing, not while the content is processed. Keep
`LOCK_TTL_SECONDS` longer than your longest crawl. Otherwise another process can treat a running crawl's lock as
stale and crawl the same pipeline concurrently.

### Crawl checkpoints

| Property | Value |
|---|---|
| Container | `vault_crawl_checkpoints` (`COSMOS_DB_CONTAINER_CRAWL_CHECKPOINTS`) |
| Document ID | `<pipeline_id>_<executor_id>` |
| Fields | `pipeline_id`, `vault_id`, `executor_id`, `checkpoint_timestamp` (crawl start time, UTC), `worker_id` |
| Semantics | The first crawl has no checkpoint and discovers everything the executor's filters allow. Later crawls pass the checkpoint, so `azure_blob_input_discovery` returns only blobs modified after it. |
| API | `GET /api/vaults/crawl-checkpoints/{vault_id}` |

Each source worker process keeps its own schedule in memory, and the lock only prevents *concurrent* crawls. With
N source processes across all replicas, a vault can be crawled up to N times per polling interval. The second and
later crawls run from the newer checkpoint, so they're incremental and usually find nothing new. Each of these
crawls still adds a "No content discovered" record to the vault's execution list.

To **re-crawl everything**, for example after changing the pipeline, delete the vault's checkpoint document from
`vault_crawl_checkpoints`. This needs Cosmos DB data-plane write access. No API exists for it.

## Queue message model

The source worker sends messages to the Storage queue (`STORAGE_WORKER_QUEUE_NAME`, default
`contentflow-execution-requests`) through [`app/queue_client.py`](../contentflow-worker/app/queue_client.py). Each message
is a JSON envelope, defined in [`app/models.py`](../contentflow-worker/app/models.py):

```json
{
  "task_type": "content_processing",
  "payload": {
    "task_id": "task_9b1c2d3e4f50",
    "task_type": "content_processing",
    "priority": "normal",
    "pipeline_id": "invoice-extraction_bcc7d2e6",
    "pipeline_name": "invoice-extraction",
    "execution_id": "exec_3fa85f6457b1",
    "vault_id": "195ff154-e468-489f-b7e8-8e5912947fae",
    "content": [
      {
        "id": {
          "canonical_id": "https://<storage-account>.blob.core.windows.net/content/invoices/inv-001.pdf",
          "unique_id": "…",
          "source_name": "<storage-account>",
          "source_type": "azure_blob",
          "container": "content",
          "path": "invoices/inv-001.pdf",
          "filename": "inv-001.pdf"
        },
        "data": { "...": "..." }
      }
    ],
    "executed_input_executor": "discover",
    "created_at": "2026-12-11T15:10:00.010000+00:00",
    "retry_count": 0,
    "max_retries": 3
  }
}
```

- `content` holds the whole batch yielded by the input executor, with all items' identifiers and data, so one message equals one vault execution.
- `executed_input_executor` tells the processing worker to skip that executor, because it has already run.
- `priority` is always `normal`. It's informational only, because Storage queues have no priorities.
- An `InputSourceTask` type (`input_source_loading`) exists in the model but isn't produced or consumed by the current workers.
- Messages are sent without an explicit time-to-live, so the Storage queue default of 7 days applies.
- A Storage queue message is limited to 64 KiB. Very large discovery batches with rich `data` should use a smaller `batch_size`.

## Processing workers

Each processing worker process ([`app/worker/processing_worker.py`](../contentflow-worker/app/worker/processing_worker.py)) loops:

1. It receives up to `QUEUE_MAX_MESSAGES` (32) messages with a visibility timeout of
   `QUEUE_VISIBILITY_TIMEOUT_SECONDS` (300 s).
2. It processes the messages **one at a time**:
   - It parses the envelope. Messages of other task types are skipped and left on the queue.
   - It sets the vault execution to `running` (with `started_at` and `processing_worker_id`).
   - It reads the pipeline document and removes the already-executed input executor from `executors`,
     `execution_sequence` and `edges`.
   - It runs the rest of the pipeline on the batch with `PipelineExecutor.execute()`.
   - On `completed`, it sets the status and saves the output: full content when the vault has
     `save_execution_output: true`, otherwise only content identifiers. If Cosmos DB rejects the document as too
     large (`413`), each item's `data` is replaced with a note that points to the output executors.
   - On `failed`, it sets the status and error.
   - It **deletes the message** once the pipeline completes or fails. A workflow failure is final and isn't retried.
3. It sleeps `QUEUE_POLL_INTERVAL_SECONDS` (5 s), then receives again.

Vault execution statuses are `pending`, `running`, `completed` and `failed`. Unlike API executions, they have no
`cancelled` state and no cancel operation.

## Data stores

| Store | Name (default) | Written by | Purpose |
|---|---|---|---|
| Cosmos DB | `vaults` | API | Vault definitions |
| Cosmos DB | `pipelines` | API | Pipeline definitions (the worker reads them) |
| Cosmos DB | `vault_executions` | Worker | One record per queued batch, plus "no content" and failed-crawl records |
| Cosmos DB | `vault_exec_locks` | Worker | Per-pipeline discovery locks |
| Cosmos DB | `vault_crawl_checkpoints` | Worker | Incremental crawl checkpoints |
| Storage queue | `contentflow-execution-requests` | Worker | Discovery → processing hand-off |
| Blob Storage | `content` | Users, executors | Default source and output container |

All containers are created by the Bicep template with partition key `/id`. Only `pipeline_executions` (the API
path) has a default TTL (`EXECUTION_RETENTION_DAYS`). **Vault execution records aren't expired automatically.**
They're deleted when the vault is deleted. Every crawl adds at least one record. With the deployed 60-second default
interval, that's at least 1,440 records per vault per day. Set `polling_interval_seconds` to what the business
needs, and plan a cleanup routine for long-running vaults. See [Operations](11-operations.md).

The worker uses the user-assigned managed identity it shares with the API. That identity has a Cosmos DB
data-plane contributor role (`Cosmos DB SQL Data Contributor`), Storage Blob Data Contributor, Storage Queue Data
Contributor, Key Vault Secrets User, App Configuration Data Reader and Azure AI User on the AI Foundry account. See the
[Security model](04-security.md).

## Worker health API

[`app/api.py`](../contentflow-worker/app/api.py) serves three anonymous endpoints on port 8099. In Azure the worker
container app has **internal** ingress only, so they're reachable only inside the Container Apps environment.

| Route | Response |
|---|---|
| `GET /` | `{"service": "ContentFlow Worker API", "version": "1.0.0", "worker_name": "contentflow-worker"}` |
| `GET /health` | `{"status": "healthy", "timestamp": "…", "worker_name": "…"}`. This means the HTTP thread is alive. It's the container's liveness probe. |
| `GET /status` | Engine and process status (below). `503` if the engine isn't initialized. |

```json
{
  "worker_name": "contentflow-worker",
  "running": true,
  "timestamp": "2026-12-11T15:30:00+00:00",
  "processing_workers": {
    "configured": 4, "active": 4,
    "workers": [ { "id": 0, "pid": 17, "alive": true }, { "id": 1, "pid": 18, "alive": true } ]
  },
  "source_workers": {
    "configured": 2, "active": 2,
    "workers": [ { "id": 0, "pid": 21, "alive": true }, { "id": 1, "pid": 22, "alive": true } ]
  }
}
```

The API's detailed health check (`GET /api/health/worker`) calls `/status` through
`WORKER_ENGINE_API_ENDPOINT` (`https://<worker-app>.internal.<environment-domain>`). Each call reaches one worker
replica. `/health` doesn't reflect whether the worker processes are alive; use `/status` or the logs for that.

## Vault concept and lifecycle

A **vault** is a named, continuously processed collection of content. It binds one pipeline, whose first input
executor defines *where content comes from*, to the worker. Vaults have tags, an `enabled` switch and an
output-retention choice (`save_execution_output`). In the web UI, vaults appear as the knowledge stores users
browse. See the [Web UI guide](05-web-ui-guide.md).

```mermaid
sequenceDiagram
    actor Author
    participant API
    participant Cosmos as Cosmos DB
    participant SW as Source worker
    participant Q as Storage queue
    participant PW as Processing worker
    participant Blob as Blob Storage

    Author->>API: POST /api/pipelines/ (input discovery + processing + output)
    Author->>API: POST /api/vaults/ {pipeline_id}
    API->>Cosmos: vaults: enabled vault
    Author->>Blob: upload documents to the watched container/prefix
    loop every polling interval
        SW->>Cosmos: enabled vaults, lock, checkpoint
        SW->>Blob: crawl (modified after checkpoint)
        SW->>Cosmos: vault_executions: pending (batch)
        SW->>Q: ContentProcessingTask (batch)
        SW->>Cosmos: save checkpoint, release lock
    end
    PW->>Q: receive
    PW->>Cosmos: running → completed / failed
    PW->>Blob: outputs (e.g. azure_blob_output)
    Author->>API: GET /api/vaults/executions/{vault_id}
```

### 1. Author the vault pipeline

The pipeline must start with an input executor. A minimal Blob-based example:

```yaml
pipeline:
  name: invoice-vault
  description: Continuously extract text from invoices dropped under invoices/
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: content
        prefix: invoices/
        file_extensions: ".pdf"
        batch_size: 10
        polling_interval_seconds: 300
    - id: retrieve
      type: azure_blob_content_retriever
      settings:
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "processed/invoices/{year}/{month}/{day}/"
  execution_sequence: [discover, retrieve, extract, save]
```

For every setting, see the [Executor reference](07-executor-reference.md) and [Pipeline authoring](06-pipeline-authoring.md).
Don't use `${inputs.*}` or `${execution.*}` placeholders in vault pipelines, because the worker doesn't fill them in.
Approving the pipeline is good practice, but as explained above, the worker runs the current definition.

### 2. Create the vault

`POST /api/vaults/` (Author) with `name`, `pipeline_id` and optionally `description`, `tags`,
`save_execution_output` and `enabled`. See [Vaults](09-api-reference.md#vaults). Within `SCHEDULER_SLEEP_INTERVAL_SECONDS`,
the source workers pick up the vault and crawl it immediately.

### 3. Add content

Content arrives through the source the input executor watches. For Blob discovery, upload files under the
configured container and prefix:

```bash
az storage blob upload-batch --auth-mode login --account-name <storage-account> \
  --destination content --destination-path invoices/2026-12 --source ./invoices
```

The API has no upload endpoint. The web UI's vault view currently has no working upload path, so use Storage
tools, Azure Data Factory, Event Grid-driven copies, or any producer that writes to the watched location. The
uploading identity needs **Storage Blob Data Contributor**. In private mode it also needs network access to the storage account.

### 4. Discovery and processing

The first crawl discovers everything the filters allow. Later crawls pick up blobs modified after the checkpoint,
within one polling interval. Each batch becomes one vault execution and one queue message, and a processing
worker runs the rest of the pipeline on it.

### 5. Monitor

- `GET /api/vaults/executions/{vault_id}?start_date=…&end_date=…` lists status, `status_message`, `error`, the
  `source_worker_id` and `processing_worker_id`, timestamps, `number_of_items` and `content` (identifiers or full output).
- `GET /api/vaults/crawl-checkpoints/{vault_id}` shows the last crawl time.
- The web UI's vault executions view presents the same data.
- For logs and KQL, see [Operations](11-operations.md).

### 6. Pause, change or delete

| Action | How | Effect |
|---|---|---|
| Pause | `PUT /api/vaults/{id}` `{"enabled": false}` | Dropped from every source worker's schedule at its next refresh. Messages already queued are still processed. |
| Change processing | Save the pipeline | Applies to the next task processed, including tasks already queued |
| Change source settings (for example `prefix`) | Save the pipeline | The input executor is re-read from the pipeline on every crawl |
| Change the polling interval | Save the pipeline, then restart the worker (new revision) | Each source process reads `polling_interval_seconds` once, when it first schedules the pipeline |
| Re-process everything | Delete the checkpoint document | The next crawl is a full crawl |
| Delete | `DELETE /api/vaults/{id}` (Admin) | Deletes the vault, its `vault_executions` and its checkpoints. Processed outputs and source content in storage remain. A pipeline can't be deleted while a vault references it (`409`). |

## Scaling and tuning

### Replicas

| Property | Value |
|---|---|
| Replicas | Minimum 1, or `ZONE_REDUNDANT_MIN_REPLICAS` (default 3) with zone redundancy. Maximum is max(minimum, 3). |
| Scale rule | The template's HTTP scaler (10 concurrent requests). The worker receives no user traffic, so in practice it runs at its **minimum** replica count. |
| Resources | 2 vCPU and 4 GiB per replica, shared by all worker processes |
| Parallelism | Replicas × `NUM_PROCESSING_WORKERS` concurrent batches. Each processing process handles one message at a time. |

To scale on backlog, add an Azure Queue Storage (KEDA) scale rule on `contentflow-execution-requests` to the
worker container app. This is a customization that isn't in the template. Make it in
[`infra/bicep/main.bicep`](../infra/bicep/main.bicep) so `azd provision` doesn't revert it. Often the limiting
factor is model throughput (`AI_MODEL_CAPACITY` and related settings) rather than worker CPU.

### Settings

| Setting | Code default | Deployed | Guidance |
|---|---|---|---|
| `NUM_PROCESSING_WORKERS` | 0 | 4 | Raise for throughput if CPU and memory allow. Each process loads the library and executors. |
| `NUM_SOURCE_WORKERS` | 1 | 2 | 1–2 is enough. More processes don't speed up a single vault (it's locked), and they add redundant incremental crawls. |
| `QUEUE_MAX_MESSAGES` | 32 | 32 | Messages in a batch are processed sequentially under one visibility timeout. For long AI pipelines, lower it (for example 1–4) so `QUEUE_MAX_MESSAGES × typical batch time < QUEUE_VISIBILITY_TIMEOUT_SECONDS`. Otherwise messages become visible again before they're processed and run twice. |
| `QUEUE_VISIBILITY_TIMEOUT_SECONDS` | 300 | 300 | Must exceed the processing time of everything received in one batch. It's also the retry delay after an unexpected error. |
| `QUEUE_POLL_INTERVAL_SECONDS` | 5 | 5 | Idle polling interval, and the pause between batches |
| `DEFAULT_POLLING_INTERVAL_SECONDS` | 300 | 60 | Used when the input executor has no `polling_interval_seconds` |
| `SCHEDULER_SLEEP_INTERVAL_SECONDS` | 5 | 5 | How often source workers check schedules and refresh the vault list |
| `LOCK_TTL_SECONDS` | 300 | 300 | Must exceed your longest crawl |
| `MAX_TASK_RETRIES` | 3 | 3 | Written to each message as `max_retries`. See the note below. |
| `TASK_TIMEOUT_SECONDS` | 600 | 600 | **Not enforced** by the current worker. Use executor `timeout_secs` settings to bound work. |
| Input executor `batch_size` / `max_results` | executor-specific | – | Batch size determines items per message and per vault execution. Keep messages under 64 KiB. |

See the [Configuration reference](12-configuration-reference.md#worker-settings) for all worker settings and how App Configuration overrides them.

## Failure handling

The worker gives **at-least-once** processing. Design output executors to be idempotent, for example with
deterministic path and file templates and `overwrite_existing: true`.

| Failure | What happens | Operator action |
|---|---|---|
| Executor or workflow failure | Vault execution `failed` with the error. The message is deleted, with no automatic retry. | Fix the pipeline or data, then re-crawl (reset the checkpoint) or re-upload the content |
| Unexpected exception during processing (for example a transient Cosmos DB error) | Vault execution set to `failed`. The message **isn't deleted** and is processed again after the visibility timeout. | Usually self-healing. See the retry note below. |
| Processing takes longer than the visibility timeout | The message becomes visible again, and another process may run the same batch. The first process's later delete fails and is logged. | Lower `QUEUE_MAX_MESSAGES` or raise `QUEUE_VISIBILITY_TIMEOUT_SECONDS` |
| Worker process crashes | The engine restarts it within about 30 seconds. Its in-flight messages reappear after the visibility timeout. | Check the logs for the cause, such as out-of-memory |
| Replica shutdown, scale-in or new revision | Processes stop at the next safe point. Unfinished messages reappear after the visibility timeout. | None |
| Crawl error | A `failed` vault execution with the error. The checkpoint isn't advanced, so the next interval retries from the same point. | Check the source permissions and settings |
| Crawl interrupted by shutdown | The loop stops early, but the checkpoint **is** advanced to the crawl start time, so undiscovered items older than that can be skipped | After an interrupted crawl, reset the checkpoint if completeness matters |
| Lock holder dies | The lock is treated as stale after `LOCK_TTL_SECONDS` | None |
| Queue send fails | The vault execution is marked `failed` | Check the queue and RBAC |
| Output too large for Cosmos DB | Item `data` is replaced with a note, and the record is saved | Use output executors for large results. Set `save_execution_output: false`. |

> [!WARNING]
> **Retry limit.** The worker checks `retry_count >= max_retries`, but it never increments `retry_count`. A message
> that keeps raising an *unexpected* exception is therefore retried after every visibility timeout until it succeeds or
> the message expires (7 days by default). Workflow failures aren't affected because they delete the message. Monitor
> the queue length and message age, and remove poison messages manually if needed. See [Operations](11-operations.md).

## Related documents

- [REST API reference](09-api-reference.md): vault endpoints and on-demand executions
- [Pipeline authoring](06-pipeline-authoring.md) and [Executor reference](07-executor-reference.md): input executors and their settings
- [Configuration reference](12-configuration-reference.md): worker settings and App Configuration keys
- [Operations](11-operations.md): monitoring, alerts, scaling and runbooks
- [Architecture](02-architecture.md): where the worker fits in the overall design
