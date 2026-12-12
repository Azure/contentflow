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
| Definition executed | The **approved** revision snapshot (`approved_yaml`) when approval is required | The same rule: the **approved** revision when `PIPELINE_APPROVAL_REQUIRED=true` (default), otherwise the current `yaml`. Disabled pipelines aren't run. |
| Placeholders | `${inputs.*}`, `${execution.id}` and `${execution.pipeline_id}` are filled in | `${execution.id}` (the vault execution ID) and `${execution.pipeline_id}` are filled in. A pipeline that declares `${inputs.*}` parameters is skipped, because vaults can't supply them. |
| Records | `pipeline_executions` container | `vault_executions` container |
| Result | `outputs` plus an immutable `executions/<id>/result.json` artifact | Output executors in the pipeline (for example `azure_blob_output`, `ai_search_index_output`); identifiers or full output on the vault execution record |
| API | [Executions](09-api-reference.md#executions) | [Vaults](09-api-reference.md#vaults) |
| Deployed with | Both deployment profiles | Deployment profile `full` only |

> [!IMPORTANT]
> **Governance.** The worker applies the same approval rule as the API. With `PIPELINE_APPROVAL_REQUIRED=true`
> (the default, set on the worker as an environment variable only, never from App Configuration), source and
> processing workers run only the pipeline's **approved** revision (`approved_yaml`). A saved but unapproved change
> has no effect on vault processing until an approver approves it; after approval it applies to the next crawl and
> to every task processed from then on, including tasks already queued. A vault whose pipeline is disabled, has no
> approved revision or declares `${inputs.*}` parameters is **skipped**, and the worker records why (see
> [Skipped pipelines](#skipped-pipelines)). Disable or delete vaults you don't need, or deploy with
> `DEPLOYMENT_PROFILE=api-only` when continuous processing isn't required. See the [Security model](04-security.md).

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
    pw -- approved revision --> vaults
    pw -- status and output --> vexec
    pw -- executors --> out
```

The worker ([`main.py`](../contentflow-worker/main.py) and [`app/engine.py`](../contentflow-worker/app/engine.py)) is a
multi-process Python service:

1. **Startup validation** ([`app/startup.py`](../contentflow-worker/app/startup.py)). The worker checks the required settings
   (`COSMOS_DB_ENDPOINT`, `COSMOS_DB_NAME`, `STORAGE_ACCOUNT_WORKER_QUEUE_URL`, `STORAGE_WORKER_QUEUE_NAME` and
   `BLOB_STORAGE_ACCOUNT_NAME`), Cosmos DB connectivity, the existence of the five Cosmos DB containers it uses,
   and queue connectivity. It exits with code 1 if any check fails or a setting is out of range (for example
   `QUEUE_MAX_MESSAGES` outside 1–32), and at least one worker type must have a count greater than zero.
2. **Health API.** When `API_ENABLED=true`, a FastAPI app runs in a background thread on `API_HOST:API_PORT` (`0.0.0.0:8099`).
3. **Worker processes.** The `WorkerEngine` starts `NUM_PROCESSING_WORKERS` content processing processes and
   `NUM_SOURCE_WORKERS` source processes with `multiprocessing`. Each process creates its own Azure clients
   with the same credential chain (Azure CLI, then environment, then managed identity using `AZURE_CLIENT_ID`).
4. **Supervision.** Every 30 seconds the engine restarts any worker process that has died. A processing process
   also exits on purpose (exit code 70) when a timed-out pipeline ignores cancellation, so the engine replaces it
   with a clean process.
5. **Shutdown.** `SIGTERM` or `SIGINT` sets a shared stop event. Source processes stop at the next batch, and
   processing processes give an in-flight batch `SHUTDOWN_GRACE_SECONDS` (20 s) to finish before they cancel it and
   release its message back to the queue. The engine waits up to `SHUTDOWN_GRACE_SECONDS + 20` seconds (at least 30)
   per process before it terminates it. The container's termination grace period is 120 seconds.

| Setting | Code default | Deployed (Bicep / image) |
|---|---|---|
| `NUM_PROCESSING_WORKERS` | `4` | `4` |
| `NUM_SOURCE_WORKERS` | `1` | `2` |

## Source workers: discovery, locks and checkpoints

Each source worker process ([`app/worker/source_worker.py`](../contentflow-worker/app/worker/source_worker.py)) runs a
scheduling loop every `SCHEDULER_SLEEP_INTERVAL_SECONDS` (5 s):

1. **Refresh the schedule.** It queries `vaults` for enabled vaults
   (`SELECT DISTINCT c.id, c.pipeline_id FROM c WHERE c.enabled = true`). A newly seen pipeline is scheduled
   for immediate execution. Pipelines whose vaults were disabled or deleted are dropped.
2. **Select the revision that may run.** For each pipeline that is due, it reads the pipeline document and takes
   `approved_yaml` (when `PIPELINE_APPROVAL_REQUIRED=true`) or `yaml`. A disabled pipeline, a missing approved
   revision, `${inputs.*}` placeholders, a definition without an input executor or a
   [saved sub-pipeline](#saved-sub-pipelines) that can't run means the pipeline is
   [skipped](#skipped-pipelines) and checked again after one polling interval. Skipping before discovery keeps the
   checkpoint where it is, so no content is lost while the pipeline waits.
3. **Find the input executor.** It takes the **first** executor in that revision whose catalog category is `input`.
   Vault discovery needs an input executor that implements `crawl()`, such as `azure_blob_input_discovery`. An
   `input` executor that can't crawl (for example `web_scraper`) produces a failed discovery record.
4. **Polling interval.** The interval comes from the input executor's `polling_interval_seconds` setting and is
   re-read on every run, so a changed (and approved) interval applies from the next run. If the setting is missing,
   `DEFAULT_POLLING_INTERVAL_SECONDS` is used: 300 in code, 60 in deployed environments.
5. **Acquire the lock** (see below). If another process holds it, the pipeline is retried on the next loop iteration.
6. **Check the shared schedule.** If the checkpoint document shows that any process started a crawl less than one
   polling interval ago, the process skips the crawl and schedules itself for *last crawl start + interval*. So, once
   a vault has a checkpoint, all source processes on all replicas together crawl it at most once per interval.
7. **Crawl from the checkpoint.** It calls the input executor's `crawl(checkpoint_timestamp=…)`, which yields
   batches of content (sized by the executor's `batch_size`, capped by `max_results`). In the input executor's
   settings, `${execution.pipeline_id}` is filled in and `${execution.id}` becomes a per-crawl ID (`crawl_<id>`).
8. **Queue each batch.** It drops items the previous crawl already queued inside its
   [overlap window](#checkpoint-overlap). For each remaining non-empty batch it creates a `pending` record in
   `vault_executions` (with the discovered content and the `pipeline_revision`) and sends **one**
   `ContentProcessingTask` message for the whole
   batch. Between batches it renews the lock and stops the crawl if the lock was lost.
9. **Record the outcome.** The queued batch records are the record of the crawl; a crawl that finds nothing
   writes no vault execution record. A summary of every crawl (status, batches and items queued, error) is stored on
   the checkpoint document. If the crawl raises an error, the worker writes one `failed` record ("Content discovery
   failed") per polling interval.
10. **Save the checkpoint and release the lock.** **Only** when the crawl completed and every batch was queued, the
   checkpoint advances to the crawl start time, rounded down to the second, minus `CHECKPOINT_OVERLAP_SECONDS`
   (see [Checkpoint overlap](#checkpoint-overlap)). The next run is scheduled at *crawl start + interval*.

| Crawl outcome (`last_crawl_status`) | Checkpoint | Vault execution records |
|---|---|---|
| `completed` | Advanced to the crawl start (whole second) minus `CHECKPOINT_OVERLAP_SECONDS`; the items queued inside the overlap are remembered | One `pending` record per queued batch; none if nothing was found |
| `incomplete` (a batch couldn't be queued) | Unchanged, with the previous remembered items | The batch's record is `failed` with the queue error |
| `interrupted` (worker shutdown or lock lost) | Unchanged, with the previous remembered items | Records of the batches queued before the interruption |
| `failed` (the input executor raised) | Unchanged, with the previous remembered items | Records of batches queued before the error, plus one `failed` discovery record |

When the checkpoint isn't advanced, the next crawl starts from the old checkpoint and queues the earlier items
again. Processing is at-least-once, so output executors should be idempotent (see [Failure handling](#failure-handling)).

### Skipped pipelines

When a vault's pipeline can't run, the worker doesn't crawl it and keeps a vault execution record with
`status: skipped`, a `status_message` that starts with `Skipped:` and the reason in `error` and `skip_reason`.
There's **one record per vault and distinct skip condition**. A condition is the reason plus the pipeline state it
applies to (`skip_marker`: the revision considered and the pipeline's `updated_at`). The record's ID is derived from
the vault, the reason, the pipeline ID and that marker:

- The first check that finds the condition creates the record (`occurrences: 1`). Its `created_at` is when the
  condition was first seen.
- Every later check (each source process checks once per polling interval) updates the same record: it increments
  `occurrences` and sets `last_checked_at` and `updated_at`. Updates are ETag-conditional and retried; under heavy
  contention an increment can be lost, so treat `occurrences` as approximate.
- A new condition, such as another reason or a changed pipeline (a new revision that's still unapproved, an
  approval, or enabling and disabling the pipeline), starts a new record. The old record stays as history.

The worker resumes processing as soon as the pipeline can run. Skip records expire with the `vault_executions`
container TTL, counted from their last update, so a record that's still being updated doesn't expire.

| Reason (`skip_reason`) | Cause | Fix |
|---|---|---|
| `no_approved_revision` | `PIPELINE_APPROVAL_REQUIRED=true` and the pipeline has never been approved | Approve a revision (`POST /api/pipelines/{id}/approve`) |
| `pipeline_disabled` | The pipeline's `enabled` flag is `false` | Enable the pipeline, or disable the vault |
| `declares_input_parameters` | The revision contains `${inputs.<name>}` placeholders | Remove the placeholders; vaults can't supply parameters |
| `no_input_executor` | The revision has no executor of category `input` | Add an input executor such as `azure_blob_input_discovery` |
| `invalid_definition` | The revision's YAML can't be parsed or has no executors | Fix and re-approve the pipeline |
| `subpipeline_not_runnable` | A `subpipeline` step's `settings.pipeline_id` isn't a literal ID, or the saved pipeline it references doesn't exist, is disabled, has no approved revision, declares `${inputs.*}`, uses sub-pipelines by name that it doesn't define, is nested more than 5 levels deep or forms a cycle. The `status_message` names the step and the pipeline. | Fix the step, or fix, enable or approve the referenced pipeline |

### Locks

The lock prevents two source worker processes, on any replica, from crawling the same pipeline at once.

| Property | Value |
|---|---|
| Container | `vault_exec_locks` (`COSMOS_DB_CONTAINER_VAULT_EXECUTION_LOCKS`), default TTL `-1` (per-item TTL enabled) |
| Document ID | `pipeline_<pipeline_id>_lock` |
| Owner | `owner_id`: worker name, host, process ID and a random suffix, unique per process instance. `worker_id` is the readable name. |
| Acquire | `create_item`. It fails if the document exists. |
| Renew | During a crawl the owner rewrites the lock (ETag-conditional replace) at most every `LOCK_TTL_SECONDS / 3`, between batches. If the lock was taken over or removed, the crawl stops as `interrupted`. |
| Stale lock | A lock that hasn't been written for more than `LOCK_TTL_SECONDS` (300 s), judged by the document's server timestamp `_ts`, is taken over with an ETag-conditional replace, so exactly one contender wins. |
| Expiry | The lock carries `ttl` = `LOCK_TTL_SECONDS`, so Cosmos DB also deletes an abandoned lock. Correctness doesn't depend on TTL: the age check above applies even if TTL deletion is delayed. |
| Release | Deleted by the owning process after the crawl, ETag-conditional and only if its `owner_id` still matches |

A lock is held only during discovery and queueing, not while the content is processed. Because the lock is
renewed between batches, `LOCK_TTL_SECONDS` only needs to exceed the time to list and queue **one** batch.

### Crawl checkpoints

| Property | Value |
|---|---|
| Container | `vault_crawl_checkpoints` (`COSMOS_DB_CONTAINER_CRAWL_CHECKPOINTS`) |
| Document ID | `<pipeline_id>_<executor_id>` |
| Fields | `pipeline_id`, `vault_id`, `executor_id`, `checkpoint_timestamp` (start of the last **complete** crawl in whole seconds, minus the overlap, UTC), `checkpoint_overlap_seconds`, `boundary_items` and `boundary_items_truncated` (see below), `worker_id`, `pipeline_revision`, and the last crawl's summary: `last_crawl_started_at`, `last_crawl_finished_at`, `last_crawl_status`, `last_crawl_items_queued`, `last_crawl_batches_queued`, `last_crawl_batches_failed`, `last_crawl_duplicates_dropped`, `last_crawl_error` |
| Semantics | The first crawl has no checkpoint and discovers everything the executor's filters allow. Later crawls pass the checkpoint, so `azure_blob_input_discovery` returns only blobs whose `Last-Modified` is after it. The document is first written after the first complete crawl. |
| API | `GET /api/vaults/crawl-checkpoints/{vault_id}` (returns the core fields; the summary and boundary fields are in Cosmos DB) |

#### Checkpoint overlap

A source reports when an item was last modified, and the checkpoint has to separate items the crawl saw from items
it didn't. Two things make the raw crawl start time unsafe for that:

- Azure Blob Storage reports `Last-Modified` in **whole seconds**. A blob committed a few hundred milliseconds after a
  crawl listed the container, in the same second the crawl started, gets a `Last-Modified` *before* the precise crawl
  start time. `azure_blob_input_discovery` skips blobs with `Last-Modified <= checkpoint`, so with the raw crawl start
  as checkpoint that blob would never be discovered.
- The worker's clock and the storage service's clock can differ slightly.

So a complete crawl saves the checkpoint as the crawl start **rounded down to the second, minus
`CHECKPOINT_OVERLAP_SECONDS`** (default 5). The next crawl lists everything modified in that overlap window again.
To keep this exactly-once, the checkpoint document remembers, in `boundary_items`, every item queued (by this crawl
or, if it's still inside the window, an earlier one) whose last-modified time is after the new checkpoint. The next
crawl drops discovered items that match before queuing them, and counts them in `last_crawl_duplicates_dropped`.

| Detail | Behaviour |
|---|---|
| Item identity | A hash of the item's canonical ID, last-modified time and size, taken from `id.metadata` of the content item (`azure_blob_input_discovery` sets them). A blob overwritten later has a new last-modified time, so it's queued again. |
| Size | At most 5,000 remembered items per checkpoint (the newest are kept). If more items were queued inside the window, the worker logs a warning, sets `boundary_items_truncated`, and the forgotten items are queued once more by the next crawl. |
| Failed, interrupted or incomplete crawl | The previous checkpoint **and** the previous remembered items are kept. |
| Items without a last-modified time | Not remembered, so an input executor that doesn't report `last_modified` can queue items inside the overlap twice. |
| Checkpoints written by an earlier worker version | They hold the raw crawl start; the worker applies the overlap to them on the next crawl. That only recovers a blob missed by the race if no crawl completed since. For blobs missed earlier, update the blob's metadata (which changes its `Last-Modified`), re-upload it, or reset the checkpoint. |

Keep `CHECKPOINT_OVERLAP_SECONDS` above the expected clock difference between the worker and the source (a few
seconds is plenty for Azure Storage).

To **re-crawl everything**, for example after changing the pipeline, delete the vault's checkpoint document from
`vault_crawl_checkpoints`. This needs Cosmos DB data-plane write access. No API exists for it.

To **reprocess one document**, change its `Last-Modified` time so the next crawl discovers it again, for example:

```bash
az storage blob metadata update --auth-mode login --account-name <storage-account> \
  --container-name <container> --name <path/to/document.pdf> --metadata reprocess=$(date +%s)
```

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
    "pipeline_revision": 3,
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
- `pipeline_revision` is the revision whose input executor discovered the batch. The processing worker runs the
  revision that may run **when it processes** the message and records that revision on the vault execution.
- `priority` is always `normal`. It's informational only, because Storage queues have no priorities.
- `retry_count` and `max_retries` are informational. Attempts are counted with the queue's own dequeue count (see
  [Retries and poison messages](#retries-and-poison-messages)).
- An `InputSourceTask` type (`input_source_loading`) exists in the model but isn't produced by the current workers.
  The processing worker dead-letters messages of any other type, and messages it can't parse.
- Messages are sent without an explicit time-to-live, so the Storage queue default of 7 days applies.
- A Storage queue message is limited to 64 KiB. Very large discovery batches with rich `data` should use a smaller `batch_size`.

## Processing workers

Each processing worker process ([`app/worker/processing_worker.py`](../contentflow-worker/app/worker/processing_worker.py)) loops:

1. It receives up to `QUEUE_MAX_MESSAGES` messages (default **1**, at most 32) with a visibility timeout of
   `QUEUE_VISIBILITY_TIMEOUT_SECONDS` (300 s).
2. While it holds messages, a **visibility heartbeat** extends every held message (the one in progress and any
   still waiting) by `QUEUE_VISIBILITY_TIMEOUT_SECONDS` every third of that timeout. No other process receives a
   message while a live worker holds it, however long the pipeline runs. If the worker stops, messages it hasn't
   started are made visible again immediately.
3. It processes the messages **one at a time**:
   - It parses the envelope. A message that can't be parsed, has another task type or isn't a valid task is
     [dead-lettered](#retries-and-poison-messages).
   - It reads the vault execution record. If the record no longer exists (the vault was deleted), the message is
     deleted. If the record is already `completed`, `failed` or `skipped`, the message is a duplicate and is
     deleted without running the pipeline again.
   - It computes the attempt number from the message's dequeue count and fails the execution without running it if
     the attempts are exhausted.
   - It reads the pipeline and selects the revision that may run (as the source worker does). If the pipeline is
     disabled, unapproved or declares `${inputs.*}`, or a [saved sub-pipeline](#saved-sub-pipelines) it references
     can't run, the batch's vault execution is set to `skipped` (`Skipped: …`, with `skip_reason`) and the message
     is deleted.
   - It removes the already-executed input executor from `executors`, `execution_sequence` and `edges`. If that
     executor isn't part of the revision any more (the pipeline changed after discovery), the execution fails with a
     clear error; the next crawl queues content for the new revision.
   - It fills `${execution.id}` (the vault execution ID) and `${execution.pipeline_id}` everywhere in the pipeline
     document, including sub-pipelines defined next to the main pipeline.
   - It resolves the saved pipelines that `subpipeline` steps reference (see below).
   - It sets the vault execution to `running` (with `started_at`, `attempts`, `pipeline_revision`,
     `subpipeline_revisions` and `processing_worker_id`).
   - It runs the rest of the pipeline on the batch with `PipelineExecutor`, on a separate thread bounded by
     `TASK_TIMEOUT_SECONDS` (600 s). When the time is up the run is cancelled and the execution fails with
     `Pipeline did not finish within TASK_TIMEOUT_SECONDS`. If the pipeline ignores cancellation (blocking code), the
     process restarts itself after recording the failure.
   - On `completed`, it records the status together with the output in one write: full content when the vault has
     `save_execution_output: true`, otherwise only content identifiers. If Cosmos DB rejects the document as too
     large (`413`), each item's `data` is replaced with a note that points to the output executors.
   - On a pipeline failure, it records `failed` with the error.
   - It **deletes the message** once the execution is `completed`, `failed` or `skipped`. A pipeline failure or
     timeout is final and isn't retried; unexpected errors are retried (below).
4. When it received messages it polls again immediately; when the queue is empty it waits `QUEUE_POLL_INTERVAL_SECONDS` (5 s).

Vault execution statuses are `pending`, `running`, `completed`, `failed` and `skipped`. Unlike API executions,
they have no `cancelled` state and no cancel operation. Besides the API fields, the worker stores `pipeline_revision`,
`subpipeline_revisions`, `attempts`, `last_error` and `shutdown_releases` on the record in Cosmos DB.

### Saved sub-pipelines

A `subpipeline` step can run another **saved** pipeline by its ID, `settings.pipeline_id: <pipeline-id>` (the web
UI also writes the display name to `settings.pipeline`). When `pipeline_id` is present it takes precedence over a
pipeline of the same name in the document. See [Pipeline authoring](06-pipeline-authoring.md#subpipeline). The worker
applies the same rules as the API:

| Rule | Behaviour |
|---|---|
| Reference | `pipeline_id` must be the literal ID of a saved pipeline; `${...}` placeholders aren't allowed there. |
| Revision | The referenced pipeline must exist and be enabled. Its approved revision (`approved_yaml`) is used when `PIPELINE_APPROVAL_REQUIRED=true`, otherwise its current `yaml`. Only the pipeline definition selected from that YAML is used, not other pipelines in its document. |
| Parameters | The referenced definition can't declare `${inputs.*}` parameters. |
| Named sub-pipelines | A sub-pipeline the referenced definition uses by name (`settings.pipeline: <name>`) must be defined by that definition, inline or under `subpipelines:`. Otherwise it's rejected, so it never fails mid-run or picks a same-named pipeline from the parent document. To reuse another saved pipeline, reference it by `pipeline_id`. |
| Placeholders | `${execution.id}` and `${execution.pipeline_id}` in the referenced pipeline get the **parent** vault execution's values (the vault execution ID and the vault's pipeline ID). |
| Nesting | References are resolved recursively, at most 5 levels deep. A reference cycle, including one back to the parent, is rejected. |
| Where references are found | Every enabled `subpipeline` step in the document: the main pipeline, sibling pipelines in a `pipelines:` list, nested `subpipelines` and inline `settings.pipeline` definitions. Disabled steps, and an inline definition next to a `pipeline_id` (which never runs), aren't searched. |

All references are resolved **before** the run. If one can't run, the batch is set to `skipped` with
`skip_reason: subpipeline_not_runnable` and a message such as `Skipped: Sub-pipeline step 'per_doc' references saved
pipeline '<pipeline-id>', which can't run: Pipeline 'shared' has no approved revision. …`, and nothing runs. The
source worker performs the same check before discovery, so a vault waits (with a [skip record](#skipped-pipelines))
instead of queuing batches that would be skipped. The resolved definitions are handed to the library as pipelines
named `saved_<pipeline-id>`, and the revisions used are recorded on the vault execution as
`subpipeline_revisions: {"<pipeline-id>": <revision>}`. A referenced pipeline's newly approved revision applies to
the next batch processed.

### Retries and poison messages

An **unexpected error** is anything other than a pipeline result, for example a transient Cosmos DB error or a
pipeline that can't be built. The worker counts attempts with the Storage queue's `dequeue_count`, minus the number
of times the message was released on worker shutdown.

| Attempt | What happens |
|---|---|
| Below `1 + MAX_TASK_RETRIES` (default 4 attempts) | The vault execution goes back to `pending` with `last_error` and a status message such as `Attempt 1 of 4 failed; retrying in 30 s`. The message becomes visible again after a back-off of 30 s, 60 s, 120 s, … (capped at `QUEUE_VISIBILITY_TIMEOUT_SECONDS`). |
| The last attempt fails | The vault execution is `failed` (`Failed after N attempt(s)`) and the message is dead-lettered. |
| Received again after the last attempt (for example the process died during it) | The vault execution is `failed` (`Abandoned after N attempt(s)`) without running, and the message is dead-lettered. |

**Dead-lettering** copies the message to a queue named `<STORAGE_WORKER_QUEUE_NAME>-poison` (for example
`contentflow-execution-requests-poison`) **if that queue exists**, then deletes it from the work queue. The worker
never creates the poison queue; without it the message is only deleted, and the vault execution record keeps the
error and the content identifiers. Create the poison queue if you want to inspect or re-queue such messages.

## Data stores

| Store | Name (default) | Written by | Purpose |
|---|---|---|---|
| Cosmos DB | `vaults` | API | Vault definitions |
| Cosmos DB | `pipelines` | API | Pipeline definitions (the worker reads them) |
| Cosmos DB | `vault_executions` | Worker | One record per queued batch, one `skipped` record per vault and distinct skip condition, and at most one failed-discovery record per vault per polling interval |
| Cosmos DB | `vault_exec_locks` | Worker | Per-pipeline discovery locks |
| Cosmos DB | `vault_crawl_checkpoints` | Worker | Incremental crawl checkpoints and last-crawl summaries |
| Storage queue | `contentflow-execution-requests` | Worker | Discovery → processing hand-off |
| Storage queue | `contentflow-execution-requests-poison` (optional) | Worker | Dead-lettered messages, only if you create the queue |
| Blob Storage | `content` | Users, executors | Default source and output container |

All containers are created by the Bicep template with partition key `/id`. `pipeline_executions` and
`vault_executions` have a default TTL of `EXECUTION_RETENTION_DAYS` (90 days by default; `0` disables it), so vault
execution records expire automatically. They're also deleted when the vault is deleted. `vault_exec_locks` has a
default TTL of `-1`, which enables the per-document `ttl` the worker sets on locks. Crawls that find nothing add no
records, so the number of records follows the number of discovered batches rather than the polling interval. See
[Operations](11-operations.md).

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
    actor Approver
    participant API
    participant Cosmos as Cosmos DB
    participant SW as Source worker
    participant Q as Storage queue
    participant PW as Processing worker
    participant Blob as Blob Storage

    Author->>API: POST /api/pipelines/ (input discovery + processing + output)
    Approver->>API: POST /api/pipelines/{id}/approve {revision}
    Author->>API: POST /api/vaults/ {pipeline_id}
    API->>Cosmos: vaults: enabled vault
    Author->>API: POST /api/vaults/{vault_id}/content (or write to Blob directly)
    API->>Blob: files into the watched container/prefix
    loop every polling interval
        SW->>Cosmos: enabled vaults, approved revision, lock, checkpoint
        SW->>Blob: crawl (modified after checkpoint)
        SW->>Cosmos: vault_executions: pending (batch)
        SW->>Q: ContentProcessingTask (batch)
        SW->>Cosmos: save checkpoint, release lock
    end
    PW->>Q: receive (visibility renewed while processing)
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
`${execution.id}` (the vault execution ID) and `${execution.pipeline_id}` are filled in, so you can scope output
paths per batch, for example `path_template: "processed/${execution.id}/"`. Don't use `${inputs.*}` parameters:
vaults can't supply them, so such a pipeline is skipped.

With `PIPELINE_APPROVAL_REQUIRED=true` (the default), an approver must
[approve a revision](09-api-reference.md#approve-a-revision) before the vault processes anything; until then the
vault keeps a `skipped` record (`Skipped: … has no approved revision`) whose `occurrences` and `last_checked_at`
grow with every check. Later edits create a new draft
revision; the vault keeps running the approved one until the new revision is approved.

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

To upload a few files through ContentFlow, use `POST /api/vaults/{vault_id}/content` (Author or Operator). It
writes the files into the container and prefix of the first `azure_blob_input_discovery` executor of the revision
the vault runs, provided that executor points at this deployment's storage account. The web UI's vault view uses the
same endpoint. See [Upload content into a vault](09-api-reference.md#upload-content-into-a-vault).

For bulk or automated loads, use Storage tools, Azure Data Factory, Event Grid-driven copies, or any producer that
writes to the watched location. An identity that writes directly needs **Storage Blob Data Contributor**. In private
mode it also needs network access to the storage account.

### 4. Discovery and processing

The first crawl discovers everything the filters allow. Later crawls pick up blobs modified after the checkpoint,
within one polling interval. Each batch becomes one vault execution and one queue message, and a processing
worker runs the rest of the pipeline on it.

### 5. Monitor

- `GET /api/vaults/executions/{vault_id}?start_date=…&end_date=…` lists status, `status_message`, `error`, the
  `source_worker_id` and `processing_worker_id`, timestamps, `number_of_items` and `content` (identifiers or full output).
- `GET /api/vaults/crawl-checkpoints/{vault_id}` shows the checkpoint of the last complete crawl (its start, minus
  the overlap). The checkpoint
  document in Cosmos DB also holds the last crawl's status and counts.
- Records with status `skipped` mean the pipeline can't run; `last_checked_at` shows the condition still holds (see
  [Skipped pipelines](#skipped-pipelines)).
- The web UI's vault executions view presents the same data.
- For logs and KQL, see [Operations](11-operations.md).

### 6. Pause, change or delete

| Action | How | Effect |
|---|---|---|
| Pause | `PUT /api/vaults/{id}` `{"enabled": false}` | Dropped from every source worker's schedule at its next refresh. Messages already queued are still processed. |
| Stop the pipeline everywhere | Disable the pipeline (`enabled: false`) | No new crawls, and queued tasks are set to `skipped` instead of processed. Each enabled vault keeps one `skipped` record that's updated on every check until you re-enable the pipeline or disable the vault. |
| Change processing | Save the pipeline, then approve the new revision | Applies to the next task processed after approval, including tasks already queued. With `PIPELINE_APPROVAL_REQUIRED=false` it applies on save. |
| Change source settings (for example `prefix`) | Save and approve | The input executor is re-read from the approved revision on every crawl |
| Change the polling interval | Save and approve | Applies from the next scheduled run; no worker restart needed |
| Re-process everything | Delete the checkpoint document | The next crawl is a full crawl |
| Delete | `DELETE /api/vaults/{id}` (Admin) | Deletes the vault, its `vault_executions` and its checkpoints. Messages already queued for it are dropped without processing because their records no longer exist. Processed outputs and source content in storage remain. A pipeline can't be deleted while a vault references it (`409`). |

## Scaling and tuning

### Replicas

| Property | Value |
|---|---|
| Replicas | Minimum 1, or `ZONE_REDUNDANT_MIN_REPLICAS` (default 3) with zone redundancy. Maximum `WORKER_MAX_REPLICAS` (default 5), never below the minimum. |
| Scale rule | KEDA Azure Queue Storage scaler on `contentflow-execution-requests` (`vault-task-queue`), authenticated with the user-assigned managed identity: one replica per `WORKER_QUEUE_LENGTH_PER_REPLICA` (default 20) queued messages, between the minimum and maximum |
| Resources | 2 vCPU and 4 GiB per replica, shared by all worker processes |
| Parallelism | Replicas × `NUM_PROCESSING_WORKERS` concurrent batches. Each processing process handles one message at a time. |

Each source process takes part in discovery, but the shared schedule and the lock keep it to one crawl per vault per
polling interval, so more replicas add processing capacity without adding crawls. When the backlog drains and
replicas scale in, in-flight batches get `SHUTDOWN_GRACE_SECONDS` to finish and are otherwise released back to the
queue without consuming an attempt. Set `WORKER_QUEUE_LENGTH_PER_REPLICA` near `NUM_PROCESSING_WORKERS` × the number
of batches one process finishes in the time you're willing to wait. Often the limiting factor is model throughput
(`AI_MODEL_CAPACITY` and related settings) rather than worker CPU.

### Settings

| Setting | Code default | Deployed | Guidance |
|---|---|---|---|
| `PIPELINE_APPROVAL_REQUIRED` | `true` | `true` | Environment variable only (not read from App Configuration). `true` runs only approved revisions; `false` runs the current `yaml`. Keep it the same as the API's setting. |
| `NUM_PROCESSING_WORKERS` | 4 | 4 | Raise for throughput if CPU and memory allow. Each process loads the library and executors. |
| `NUM_SOURCE_WORKERS` | 1 | 2 | 1–2 per replica is enough. More processes don't add crawls (one per vault per interval) or speed up a single vault. |
| `QUEUE_MAX_MESSAGES` | 1 | 1 | Messages received per poll per processing process (1–32). Held messages stay invisible until processed, so values above 1 only help with many very short batches and can leave other processes idle. |
| `QUEUE_VISIBILITY_TIMEOUT_SECONDS` | 300 | 300 | Renewed every third of this value while a message is held, so it doesn't have to exceed the processing time. It's how long a message stays hidden after a process dies, and it caps the retry back-off. |
| `QUEUE_POLL_INTERVAL_SECONDS` | 5 | 5 | Wait after an empty poll. A process that received work polls again immediately. |
| `DEFAULT_POLLING_INTERVAL_SECONDS` | 300 | 60 | Used when the input executor has no `polling_interval_seconds` |
| `SCHEDULER_SLEEP_INTERVAL_SECONDS` | 5 | 5 | How often source workers check schedules and refresh the vault list |
| `CHECKPOINT_OVERLAP_SECONDS` | 5 | 5 | Seconds the checkpoint is set before the crawl start (rounded down to the second); items queued inside this window are remembered so they're queued once. Must be at least 1; keep it above the clock difference between the worker and the source. |
| `LOCK_TTL_SECONDS` | 300 | 300 | Lock age after which it's treated as stale, and the lock document's `ttl`. Must exceed the time to list and queue one batch. |
| `MAX_TASK_RETRIES` | 3 | 3 | Retries after an unexpected processing error; a message is attempted at most `1 + MAX_TASK_RETRIES` times |
| `TASK_TIMEOUT_SECONDS` | 600 | 600 | Maximum pipeline run time for one batch. Applies to vault processing only; API executions use the pipeline's `timeout`. |
| `SHUTDOWN_GRACE_SECONDS` | 20 | 20 | Time an in-flight batch may keep running after a shutdown signal before it's cancelled and released. Keep it well below the 120 s termination grace period. |
| Input executor `batch_size` / `max_results` | executor-specific | – | Batch size determines items per message and per vault execution. Keep messages under 64 KiB, and size batches so one batch finishes within `TASK_TIMEOUT_SECONDS`. |

See the [Configuration reference](12-configuration-reference.md#worker-settings) for all worker settings and how App Configuration overrides them.

## Failure handling

The worker gives **at-least-once** processing. Design output executors to be idempotent, for example with
deterministic path and file templates and `overwrite_existing: true`.

| Failure | What happens | Operator action |
|---|---|---|
| Executor or workflow failure | Vault execution `failed` with the error. The message is deleted, with no automatic retry. | Fix the pipeline or data, then re-crawl (reset the checkpoint) or re-upload the content |
| Pipeline exceeds `TASK_TIMEOUT_SECONDS` | The run is cancelled, the vault execution is `failed` with a timeout error and the message is deleted. A run that ignores cancellation also restarts its worker process. | Use smaller batches, raise the timeout, or bound executors with their `timeout_secs` settings |
| Pipeline can't run (disabled, unapproved, `${inputs.*}`, saved sub-pipeline can't run) | No crawl; one `skipped` record per vault and condition, updated on every check; queued tasks are set to `skipped` and their messages deleted | Approve or enable the pipeline, or disable the vault |
| Unexpected exception during processing (for example a transient Cosmos DB error) | Vault execution back to `pending` with `last_error`; retried after a back-off, up to `1 + MAX_TASK_RETRIES` attempts, then `failed` and dead-lettered | Usually self-healing. Inspect the poison queue (if created) for exhausted messages. |
| Long-running batch | The visibility heartbeat keeps the message hidden, so no other process runs it | None |
| Worker process crashes | The engine restarts it within about 30 seconds. Its messages reappear after the visibility timeout (300 s) and the attempt counts towards the retry limit. | Check the logs for the cause, such as out-of-memory |
| Replica shutdown, scale-in or new revision | In-flight batches get `SHUTDOWN_GRACE_SECONDS`; unfinished ones are released immediately and set back to `pending` without consuming an attempt. Crawls stop as `interrupted`. | None |
| Duplicate delivery of a finished batch | The message is deleted without running the pipeline again | None |
| Crawl error | One `failed` discovery record per polling interval. The checkpoint isn't advanced, so the next crawl retries from the same point. | Check the source permissions and settings |
| Crawl interrupted (shutdown or lock lost) | The crawl stops; the checkpoint isn't advanced, so the next crawl covers the remaining items (and re-queues the ones already queued) | None |
| Lock holder dies | The lock is taken over once it's older than `LOCK_TTL_SECONDS`; Cosmos DB also deletes it through its `ttl` | None |
| Queue send fails | The batch's vault execution is marked `failed` and the checkpoint isn't advanced, so the next crawl queues the batch again | Check the queue and RBAC |
| Output too large for Cosmos DB | Item `data` is replaced with a note, and the record is saved | Use output executors for large results. Set `save_execution_output: false`. |
| Vault deleted with messages still queued | The messages are dropped because their records no longer exist | None |

Monitor the queue length and the age of the oldest message; a growing backlog means the worker needs more
replicas or processes, or that pipelines are slow. See [Operations](11-operations.md).

## Related documents

- [REST API reference](09-api-reference.md): vault endpoints and on-demand executions
- [Pipeline authoring](06-pipeline-authoring.md) and [Executor reference](07-executor-reference.md): input executors and their settings
- [Configuration reference](12-configuration-reference.md): worker settings and App Configuration keys
- [Operations](11-operations.md): monitoring, alerts, scaling and runbooks
- [Architecture](02-architecture.md): where the worker fits in the overall design
