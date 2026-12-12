# Operations

This document is the operator's handbook for a running ContentFlow deployment: what to monitor, where the logs are,
ready-made queries, alerts, scaling, durability behaviour, retention, backup and recovery, upgrades and runbooks for
common incidents.

## Contents

- [Operating model](#operating-model)
- [Monitoring and diagnostics](#monitoring-and-diagnostics)
- [Health endpoints](#health-endpoints)
- [Alerts](#alerts)
- [Scaling](#scaling)
- [Execution durability in operation](#execution-durability-in-operation)
- [Retention and data lifecycle](#retention-and-data-lifecycle)
- [Backup and recovery](#backup-and-recovery)
- [Upgrades and change management](#upgrades-and-change-management)
- [Security operations](#security-operations)
- [Runbooks](#runbooks)

## Operating model

| Responsibility | Typical owner | Tools |
|---|---|---|
| Platform (Azure resources, networking, identity) | Cloud platform team | azd, Bicep or Terraform, Azure Monitor |
| Application releases (images, catalog) | ContentFlow product team | `azd deploy` |
| Pipeline authoring and approval | Business/solution teams (Authors, Approvers) | Web UI, API |
| Access management (app roles, allowed workloads) | Identity team | Entra admin center, azd variables |
| Monitoring and incident response | Operations | Application Insights, Log Analytics, alerts |

## Monitoring and diagnostics

| Data | Location | Retention |
|---|---|---|
| API requests, dependencies (Cosmos DB, Storage, Azure OpenAI), exceptions | Application Insights `AppRequests`, `AppDependencies`, `AppExceptions` | Workspace retention (30 days by default) |
| Application logs and audit events | Application Insights `AppTraces` (`Properties.audit_action`) | Workspace retention |
| Container stdout/stderr | Log Analytics `ContainerAppConsoleLogs` | Workspace retention |
| Container platform events (pulls, probes, restarts, scaling) | Log Analytics `ContainerAppSystemLogs` | Workspace retention |
| Key Vault access | Log Analytics `AzureDiagnostics` (`ResourceProvider == "MICROSOFT.KEYVAULT"`) | Workspace retention |
| Execution status, events, outputs | Cosmos DB `pipeline_executions`; API `GET /api/pipelines/executions/{id}` | `EXECUTION_RETENTION_DAYS` |
| Vault processing records | Cosmos DB `vault_executions`; API `GET /api/vaults/executions/{vault_id}` | `EXECUTION_RETENTION_DAYS` |

> [!NOTE]
> Container logs reach Log Analytics through an Azure Monitor diagnostic setting on the Container Apps environment
> (resource-specific tables without the `_CL` suffix). Allow 5–10 minutes of ingestion delay.

### Useful queries

Container logs for one app:

```kusto
ContainerAppConsoleLogs
| where ContainerAppName startswith "api-"        // or "worker-", "web-"
| project TimeGenerated, RevisionName, ReplicaName, Log
| order by TimeGenerated desc
| take 200
```

Platform events (restarts, probe failures, image pulls):

```kusto
ContainerAppSystemLogs
| where TimeGenerated > ago(1h)
| project TimeGenerated, ContainerAppName, Reason, Log
| order by TimeGenerated desc
```

API failures by operation:

```kusto
AppRequests
| where TimeGenerated > ago(24h) and Success == false
| summarize Count = count() by Name, ResultCode
| order by Count desc
```

Azure OpenAI latency and throttling:

```kusto
AppDependencies
| where TimeGenerated > ago(24h) and Target has "openai.azure.com"
| summarize Calls = count(), Throttled = countif(ResultCode == "429"), P95ms = percentile(DurationMs, 95) by bin(TimeGenerated, 15m)
| render timechart
```

Execution lifecycle (audit trail for one execution or all failures):

```kusto
AppTraces
| where isnotempty(Properties.audit_action) and tostring(Properties.audit_action) startswith "execution."
| project TimeGenerated, Action = tostring(Properties.audit_action), Execution = tostring(Properties.audit_resource_id),
          Outcome = tostring(Properties.audit_outcome), Caller = tostring(Properties.audit_caller_object_id)
| order by TimeGenerated desc
```

Authentication and authorization failures:

```kusto
AppTraces
| where tostring(Properties.audit_action) in ("authentication.failed", "authorization.denied")
| summarize Count = count() by Action = tostring(Properties.audit_action), bin(TimeGenerated, 15m)
```

A request's `x-correlation-id` response header appears in the API logs; ask users to include it in incident reports.

## Health endpoints

| Endpoint | Auth | Meaning |
|---|---|---|
| API `GET /healthz` | Anonymous | Process is serving (liveness, startup probe) |
| API `GET /readyz` | Anonymous | Cosmos DB client initialised and the execution runner alive (readiness probe) |
| API `GET /api/health/` | Reader | App Configuration, Cosmos DB, Blob Storage, queue and worker checks: `connected`, `degraded`, `error` |
| Worker `GET /health`, `/status` (port 8099, internal) | Internal ingress only | Worker engine and process state; see [Worker and vaults](10-worker-and-vaults.md#worker-health-api) |

## Alerts

Created by [`alerts.bicep`](../infra/bicep/modules/alerts.bicep) (Terraform: [`monitoring`](../infra/terraform/modules/monitoring/main.tf)) on the Application Insights workspace, evaluated every
15 minutes over a 15-minute window, with an e-mail action group when `ALERT_EMAIL` is set:

| Rule | Condition | Severity | Typical action |
|---|---|---|---|
| `execution-failures` | Any `execution.failed` or `execution.abandoned` | 2 | Inspect the execution's error and events; see [runbook](#an-execution-failed) |
| `execution-recoveries` | Any `execution.recovered` | 3 | A replica stopped mid-execution; check restarts and resource pressure |
| `api-server-errors` | More than 5 API 5xx responses | 2 | Check `AppExceptions` and dependency health |
| `authentication-failures` | More than 50 authentication failures or denials | 2 | Misconfigured client or probing; check callers and IPs |

Tune thresholds in `alerts.bicep` (or the Terraform `monitoring` module) to the workload. Consider adding rules for vault execution failures (worker logs),
Azure OpenAI throttling (`AppDependencies` 429s) and Container Apps restarts (`ContainerAppSystemLogs`).

## Scaling

| Component | Default | Scale levers |
|---|---|---|
| API | 1–2 replicas (min 3 with zone redundancy), HTTP rule at 10 concurrent requests | Replica range in `main.bicep` / `apps.tf`; `EXECUTION_RUNNER_CONCURRENCY` (4 executions per replica); CPU/memory |
| Worker | 1–5 replicas (min 3 with ZR), scaled on queue length (one replica per 20 queued tasks); 2 source + 4 processing processes per replica | `WORKER_MAX_REPLICAS`, `WORKER_QUEUE_LENGTH_PER_REPLICA`, `NUM_PROCESSING_WORKERS`, `NUM_SOURCE_WORKERS`, `QUEUE_MAX_MESSAGES`, polling intervals |
| Web | 1 replica (3 with ZR) | Rarely needed |
| Azure OpenAI | 100K TPM per deployment (GlobalStandard) | `AI_MODEL_CAPACITY`, `AI_CU_*_CAPACITY`; executor `max_concurrent` |
| Cosmos DB | Serverless | Serverless suits bursty, moderate load; move to provisioned or autoscale throughput for sustained high volume |
| Pipeline | Per executor | `max_concurrent`, batch sizes, `timeout_secs` ([Pipeline authoring — performance](06-pipeline-authoring.md#batching-concurrency-and-performance)) |

Guidelines:

- The API's HTTP scale rule doesn't see queued executions. For heavy on-demand load, raise the minimum replicas or
  `EXECUTION_RUNNER_CONCURRENCY` rather than relying on HTTP scaling.
- AI throughput is usually the bottleneck. Match executor concurrency × replicas to the TPM you deployed, and watch
  for 429s.
- Long-running bulk work belongs in vaults (worker), not in on-demand executions that occupy API capacity.

## Execution durability in operation

| Event | What happens | Operator action |
|---|---|---|
| New revision rolled out (`azd deploy`, `azd provision`) | Old replicas stop claiming, drain running executions for up to 240 s, then release unfinished ones to `pending`; a new replica claims them | None; check `execution.released` / `execution_started` events |
| Replica crash or node loss | The lease (60 s) expires and another replica recovers the execution (`execution.recovered`) | Investigate the cause if recoveries repeat |
| Execution exceeds `EXECUTION_MAX_ATTEMPTS` (3) | Marked `failed` (`execution.abandoned`) | Find out why it can't complete (timeouts, memory) |
| User cancels | Flag set; the owning replica stops at its next heartbeat | — |
| Pipeline timeout | `failed` with "Execution timed out after N seconds" | Increase the pipeline `timeout` or split work |

Vault processing has different semantics (queue visibility, no automatic retry on failure); see
[Worker and vaults — Failure handling](10-worker-and-vaults.md#failure-handling).

## Retention and data lifecycle

| Data | Mechanism | Setting |
|---|---|---|
| Execution records | Cosmos DB TTL on `pipeline_executions` and `vault_executions` | `EXECUTION_RETENTION_DAYS` (90; `0` = keep) |
| Result artifacts `content/executions/<id>/result.json` | Blob lifecycle rule | Same setting |
| Deleted blobs and containers | Soft delete | 7 days |
| Pipelines, revisions, vaults | Kept until deleted | — |
| Pipeline outputs, source documents, uploads | Not managed by ContentFlow | Add lifecycle rules for your output paths |
| Logs | Log Analytics retention | 30 days by default |

## Backup and recovery

| Component | Protection | Recovery |
|---|---|---|
| Cosmos DB | Continuous backup, 7-day point-in-time restore | Restore to a new account, then point the deployment at it (or copy items back) |
| Blob Storage | Soft delete (7 days), LRS/ZRS | Undelete; for regional resilience add object replication or GRS |
| Key Vault | Soft delete 90 days, purge protection | Recover deleted secrets or the vault |
| Configuration | Infrastructure as code + azd environment | Redeploy with `azd up` |
| Pipelines | Stored in Cosmos DB | Export YAML regularly (API `GET /api/pipelines/{id}`) to source control |

ContentFlow is single-region. For a regional outage, redeploy the template in another region and restore data. Define
RPO/RTO with the customer and add geo-replication if required.

## Upgrades and change management

| Change | Procedure |
|---|---|
| New ContentFlow release | Review release notes; deploy to a test environment; `azd deploy`; verify; promote |
| Infrastructure changes | `azd provision --preview` first; check for replacements and deletes; then `azd provision` |
| Executor catalog changes | Bump the executor's `version` in [`executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml); redeploy API and worker |
| Model upgrades and retirements | Deploy the new model (`AI_MODEL_*`), test pipelines, switch `AZURE_OPENAI_DEPLOYMENT_NAME`; pipelines pinned to retired deployments fall back to the default automatically |
| Dependency updates | Dependabot PRs → local tests and audits ([Local development](13-local-development.md#dependency-audits)) → release |
| Pipeline changes | Author saves (new revision) → Approver approves → executions use the new revision |
| Rollback | Redeploy the previous commit or activate the previous Container Apps revision |

## Security operations

- Review app role assignments (Enterprise applications → `contentflow-api-<env>` → Users and groups) quarterly.
- Review `AUTH_ALLOWED_CLIENT_APP_IDS` and `API_ADDITIONAL_CORS_ORIGINS` after integration changes.
- Rotate external-system credentials in Key Vault; never put them in pipelines.
- Watch the `authentication-failures` alert and the audit trail for unusual approvals or deletions.
- In private mode, rotate the jumpbox password (`az vm user update`) and deallocate the jumpbox when idle.
- Keep `PIPELINE_ALLOW_SELF_APPROVAL=false` in production.

See [Security](04-security.md) for the full model.

## Runbooks

### An execution failed

1. Get the execution: `GET /api/pipelines/executions/{id}` (UI: execution details). Read `error` and the last events.
2. Common causes: a missing Key Vault secret (`SecretResolutionError`), an input blob that doesn't exist or isn't in an
   allowlisted container, a model deployment name that doesn't exist, AI throttling (429), executor settings errors.
3. For dependency errors, query `AppDependencies` for the execution's time range.
4. Fix the pipeline (new revision → approval) or the data, and execute again.

### Executions stay `pending`

1. Check the API is ready: `GET /readyz` (`503` means the runner or Cosmos DB isn't healthy).
2. Check `EXECUTION_RUNNER_ENABLED` isn't `false` and replicas are running (`ContainerAppSystemLogs`).
3. Look for runner errors in `ContainerAppConsoleLogs` for `api-*` ("Execution runner poll failed").
4. In private mode check Cosmos DB private DNS resolution from the environment.

### The API returns 401 for a valid user

1. The user lacks an app role (assign it) or signed in to a different tenant.
2. For workloads: the client ID isn't in `AUTH_ALLOWED_CLIENT_APP_IDS` (both the platform and the app check it).
3. The token audience isn't `api://<api-client-id>`; request the right scope.
4. Many failures from one IP trigger the failure rate limit (`429` with `Retry-After: 60`).

### The web app loops on sign-in or shows an error after sign-in

1. Check the web app registration has the SPA redirect URI for the web origin and the web redirect URI
   `<web>/.auth/login/aad/callback` with ID token issuance enabled (re-run `azd provision` to let the hook fix it).
2. Check the user can consent or the API scope is pre-authorized.
3. Clear cookies for the web origin and `login.microsoftonline.com`.

### The vault isn't processing new documents

1. Vault `enabled`, pipeline's first executor is an input executor, documents are under the watched path.
2. Vault executions `skipped`: the pipeline is disabled, has no approved revision, references a saved sub-pipeline
   that isn't runnable, or needs `${inputs.*}` parameters. Read `status_message`, then enable or approve.
3. Worker replicas running (the worker scales on queue length, minimum 1); worker console logs for crawl and
   processing messages.
4. Polling interval not elapsed (`polling_interval_seconds` or `DEFAULT_POLLING_INTERVAL_SECONDS`, 60 s deployed);
   documents older than the crawl checkpoint are not rediscovered — reset the checkpoint (see
   [Worker and vaults](10-worker-and-vaults.md#crawl-checkpoints)).
5. Vault executions `failed`: read their error. A task is retried `MAX_TASK_RETRIES` times with back-off before it
   fails; create a `<queue>-poison` queue to keep failed messages for inspection.

### Azure OpenAI throttling (429)

1. Confirm with the throttling query above.
2. Reduce executor `max_concurrent`, or raise the deployment capacity (`AI_MODEL_CAPACITY`) within quota.
3. Spread heavy jobs over time (vault polling intervals, smaller batches).

### Restore a deleted pipeline

1. Restore Cosmos DB to a point in time before the deletion (new account).
2. Read the pipeline document from the restored account and recreate it through the API (it becomes a new draft
   revision that needs approval).

### Containers don't start after a deployment

1. `ContainerAppSystemLogs` for image pull failures (`AcrPull` role, registry private DNS in private mode) and probe
   failures.
2. `ContainerAppConsoleLogs` for startup errors such as `Security configuration error` (for example
   `AUTH_ENABLED=false` outside development) or missing required settings.
3. Roll back by redeploying the previous version.

More symptoms and fixes: [Troubleshooting](14-troubleshooting.md).
