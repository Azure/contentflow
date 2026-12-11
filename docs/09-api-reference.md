# ContentFlow REST API reference

This reference describes the ContentFlow REST API (`contentflow-api`). It covers authentication,
the app roles that protect each endpoint, every endpoint with request and response examples, the durable
execution contract (`202 Accepted`, polling, idempotency, cancellation, result artifacts and event streams),
the error model, and end-to-end examples in `curl` and Python. Everything here has been checked against the
code in [`contentflow-api/`](../contentflow-api/).

## Contents

- [Overview](#overview)
- [Authentication](#authentication)
- [Roles and permissions](#roles-and-permissions)
- [Endpoint summary](#endpoint-summary)
- [Pipelines](#pipelines)
- [Executions](#executions)
- [Content](#content)
- [Executor catalog](#executor-catalog)
- [Vaults](#vaults)
- [Health and identity](#health-and-identity)
- [Errors](#errors)
- [Limits, rate limiting, CORS and response headers](#limits-rate-limiting-cors-and-response-headers)
- [End-to-end examples](#end-to-end-examples)
- [Related documents](#related-documents)

## Overview

The API is a FastAPI application. It stores pipelines, vaults and executions in Azure Cosmos DB, runs
pipeline executions in a durable background runner inside each API replica, accepts document uploads for
executions and vaults, and writes execution results to Azure Blob Storage. The web UI uses the same API, so
anything the UI does can also be automated.

| Item | Value |
|---|---|
| Base URL (Azure) | `https://<api-host>/api`. `azd env get-value API_ENDPOINT` returns `https://<api-host>`. |
| Base URL (local) | `http://localhost:8090/api` (see [Local development](13-local-development.md)) |
| Anonymous routes | `GET /`, `GET /healthz`, `GET /readyz` (outside `/api`) |
| Content type | `application/json`. Uploads are `multipart/form-data`; the execution event stream is `text/event-stream`. |
| OpenAPI / Swagger UI | `/openapi.json`, `/docs`, `/redoc`. Served only when `API_DOCS_ENABLED=true`; this is the default only when `ENVIRONMENT` is `development`, `dev`, `local` or `test`. Deployed environments don't serve them. |
| API version | `0.2.0` (`AppSettings.VERSION`) |

Some design choices shape the whole API:

- **Identity on every call.** Each `/api` route requires a Microsoft Entra ID access token for the
  ContentFlow API app registration. Authorization comes from five app roles in the token. There are no API keys.
- **Governed execution.** Pipelines are versioned as *revisions*. Only an *approved* revision can be executed,
  and by default the author of a revision can't approve it (separation of duties).
- **Asynchronous, durable execution.** `POST /execute` returns `202 Accepted` right away. The execution is
  stored as a durable job in Cosmos DB, and an API replica claims it under a lease. It survives replica
  restarts, scale-in and new revisions. Clients poll a status resource or stream events.
- **Fail-closed defaults.** CORS is off unless origins are configured. Validation errors never echo
  submitted values. Unhandled errors return a generic message with a correlation ID.

> [!NOTE]
> Collection routes (`/api/pipelines/`, `/api/vaults/`, `/api/executors/`, `/api/health/` and `/api/content/`)
> answer both with and without the trailing slash, and so do the upload routes. The API never redirects. The
> canonical form, used in this reference and by the web UI, has the trailing slash for collections and none for
> `POST /api/content/uploads`. Item routes such as `/api/pipelines/{id}` have no trailing slash; adding one returns `404`.

### Deployment profiles change the surface

| Setting (azd variable → API setting) | Effect on the API |
|---|---|
| `DEPLOYMENT_PROFILE=api-only` → `FEATURE_VAULTS_ENABLED=false` | The `/api/vaults/*` routes aren't registered (`404`). No worker or web app is deployed. |
| `PIPELINE_AUTHORING_ENABLED=false` → `FEATURE_PIPELINE_AUTHORING_ENABLED=false` | `POST /api/pipelines/`, `POST /api/pipelines/{id}/approve` and `DELETE /api/pipelines/{id}` return `404` with `"<feature> is not enabled in this deployment profile"`. Pipelines are then managed directly in Cosmos DB by a controlled process. |
| `EXECUTION_ALLOWED_PIPELINES` (API setting) | When set, only the listed pipeline IDs or names can be executed. Other pipelines return `404 Pipeline not found` on `execute`, and [sub-pipeline steps](#sub-pipelines) that reference them return `400`. |

See the [Configuration reference](12-configuration-reference.md) for every setting.

### Settings that only environment variables can set

The API reads its operational settings (endpoints, account and database names, `LOG_LEVEL`, server options)
from Azure App Configuration (`contentflow.common.*`, `contentflow.api.*`) and then from environment variables.
Security, governance, limit and upload settings are read **from environment variables only**, so write access to
the configuration store can't weaken them:

| Environment-only settings | |
|---|---|
| Names | `ENVIRONMENT`, `DEBUG`, `API_DOCS_ENABLED`, `MAX_REQUEST_BODY_BYTES` |
| Prefixes | `AUTH_*`, `CORS_*`, `PIPELINE_*`, `FEATURE_*`, `EXECUTION_*`, `RATE_LIMIT_*`, `UPLOAD_*` |

If App Configuration holds one of these keys, the API ignores it and logs the warning
`Ignoring App Configuration value for '<key>': security, governance and limit settings are read from environment variables only`.
Set them as container environment variables instead (the Bicep templates do).

## Authentication

### Token validation

Every `/api` request must carry `Authorization: Bearer <access-token>`. The API validates the token itself
([`app/core/auth.py`](../contentflow-api/app/core/auth.py)) and accepts it only when all of these are true:

| Check | Rule |
|---|---|
| Algorithm and key | RS256, with a `kid` that matches the tenant's published signing keys (`https://login.microsoftonline.com/<tenant-id>/discovery/v2.0/keys`). Keys are cached for one hour, and an unknown `kid` triggers at most one refresh every five minutes. |
| Issuer | `https://login.microsoftonline.com/<tenant-id>/v2.0` or `https://sts.windows.net/<tenant-id>/` (v2 and v1 tokens) |
| Tenant | The `tid` claim equals `AUTH_TENANT_ID` |
| Audience | One of `AUTH_AUDIENCES`. The default is `api://<api-client-id>` and `<api-client-id>`. |
| Lifetime | `exp` and `iat` are valid, with 60 seconds of clock skew. `exp`, `iat`, `iss`, `aud`, `tid` and `oid` are required. |
| Calling application | When `AUTH_ALLOWED_CLIENT_APP_IDS` is set, `azp` (v2) or `appid` (v1) must be in the list |
| Delegated (user) token | The token has an `scp` claim that must contain `AUTH_REQUIRED_SCOPE` (`user_impersonation`) |
| Application token | The token has `idtyp=app` or no `scp`, and it must carry at least one ContentFlow app role |

Only the five known role values are kept from the `roles` claim. Other roles are ignored.

### Delegated tokens (users)

Users sign in through a client application that requests the delegated scope
`api://<api-client-id>/user_impersonation`. The azd `preprovision` hook
([`infra/scripts/entra_app_registrations.py`](../infra/scripts/entra_app_registrations.py)) sets up two registrations:

- **API registration** `contentflow-api-<env-name>`. It defines the identifier URI `api://<api-client-id>`, the
  `user_impersonation` scope, the five app roles and v2 access tokens. Its service principal requires assignment
  (`appRoleAssignmentRequired=true`), so Entra ID issues tokens for the API only to users and applications that
  have been assigned a role.
- **Web SPA registration** `contentflow-web-<env-name>`. It's pre-authorized for the scope, and its redirect URIs
  include the deployed web origin plus `http://localhost:8080` and `http://localhost:5173`.

The hook assigns `ContentFlow.Admin` to the signed-in deploying user. Change this with
`ENTRA_DEPLOYER_ROLES`, for example `ContentFlow.Author,ContentFlow.Operator`. Assign roles to other users and
groups in **Enterprise applications → contentflow-api-<env-name> → Users and groups**.

> [!IMPORTANT]
> `az account get-access-token --scope api://<api-client-id>/user_impersonation` doesn't work out of the box.
> The Azure CLI isn't pre-authorized for the scope, so consent is required, and its client ID isn't in the
> approved client allowlist. To call the API as a user from scripts, register your own public client and add
> it to the allowlist. See [Delegated token for a script](#delegated-token-for-a-script-device-code).

### Application tokens (workloads)

Workloads such as a Logic App, a Function, a batch job or another service use the client credentials flow or
a managed identity, with the scope `api://<api-client-id>/.default`. These tokens have no `scp`. They're
accepted only when the workload's service principal has been assigned at least one ContentFlow app role
(usually `ContentFlow.Operator`). The token's `roles` claim then carries that role.

### Approved client applications

`AUTH_ALLOWED_CLIENT_APP_IDS` limits which client applications can call the API. The check uses the `azp` or
`appid` claim, which is the application that obtained the token, not the user. In Azure deployments the list
is the web SPA client ID plus the comma-separated azd variable `AUTH_ALLOWED_CLIENT_APP_IDS`. Add the client
ID of every workload or tool before it calls the API:

```bash
azd env set AUTH_ALLOWED_CLIENT_APP_IDS "<workload-client-id>,<cli-client-id>"
azd provision
```

The same list also becomes the Container Apps authentication `allowedApplications` policy, so one setting
controls both layers. A token from an application that isn't on the list gets `403` with
`"Client application is not approved to call this API"`, or a platform `403` from Container Apps authentication.

### Container Apps authentication in front of the API

When `ENABLE_CONTAINER_APPS_AUTH=true` (the default), Container Apps built-in authentication (EasyAuth) validates
Entra tokens before requests reach the container:

- Requests without a valid token for `api://<api-client-id>` or `<api-client-id>` get a platform `401`.
- The anonymous paths `/`, `/healthz` and `/readyz` are excluded for probes.
- Application filtering (`allowedApplications`) uses the approved client list.
- The token store is disabled, so EasyAuth keeps no session state.

The application still runs its own validation and role checks. EasyAuth is defense in depth, not a substitute.
Platform rejections don't carry the API's `X-Correlation-ID` header or JSON body. For the full layering, see
the [Security model](04-security.md).

### Development mode

With `AUTH_ENABLED=false` **and** `ENVIRONMENT` set to `development`, `dev`, `local` or `test`, every request is
treated as a synthetic principal named `local-development` with the `ContentFlow.Admin` role. In any other
environment the API refuses to start with `AUTH_ENABLED=false`. If the setting changes at runtime, requests get
`503 Authentication is not configured`. Deployed containers always run with `ENVIRONMENT=production` and
`AUTH_ENABLED=true`.

## Roles and permissions

The app roles are defined on the API registration. The role IDs below are the ones the azd hook creates.
If you manage the registrations yourself (`ENTRA_SETUP=false`), use your own IDs.

| Role (value) | App role ID | Grants |
|---|---|---|
| `ContentFlow.Reader` | `65e1242d-260c-40de-98ae-7a51dcc8edbd` | Read pipelines (credentials redacted), the executor catalog, vaults, **all** executions and their results, the execution content container and detailed health |
| `ContentFlow.Operator` | `58e0c369-22f9-450b-8276-0f4bb420d269` | Upload and browse execution content; execute approved pipelines; read, stream and cancel **own** executions and download their results; upload content into vaults |
| `ContentFlow.Author` | `f20cc42b-c554-4e8f-931a-8a96cd9ca508` | Create and update pipelines and vaults; upload content into vaults |
| `ContentFlow.Approver` | `46d255ca-da72-4f6f-ac72-60f2376e1167` | Approve the current revision of a pipeline, but not one they authored |
| `ContentFlow.Admin` | `f0eff0f1-cf7b-4c5a-9b4d-e734f9bab1da` | Everything, including deletion. `Admin` satisfies every role check. |

Roles combine. A caller with both `Operator` and `Reader` sees every execution. When Operators ask for an
execution they didn't start, they get `404 Execution not found`, not `403`, so the response doesn't reveal that
the execution exists.

### Role matrix

✅ = allowed. "own" = only executions whose `created_by` equals the caller's object ID.

| Method | Path | Reader | Operator | Author | Approver | Admin |
|---|---|:-:|:-:|:-:|:-:|:-:|
| GET | `/api/auth/me` | ✅ | ✅ | ✅ | ✅ | ✅ |
| GET | `/api/health/` | ✅ | | | | ✅ |
| GET | `/api/health/{service_name}` | ✅ | | | | ✅ |
| GET | `/api/pipelines/` | ✅ | ✅ | ✅ | ✅ | ✅ |
| GET | `/api/pipelines/{pipeline_id_or_name}` | ✅ | ✅ | ✅ | ✅ | ✅ |
| POST | `/api/pipelines/` | | | ✅ | | ✅ |
| POST | `/api/pipelines/{pipeline_id}/approve` | | | | ✅ ¹ | ✅ ¹ |
| DELETE | `/api/pipelines/{pipeline_id}` | | | | | ✅ |
| POST | `/api/pipelines/{pipeline_id}/execute` | | ✅ | | | ✅ |
| GET | `/api/pipelines/executions/{execution_id}` | ✅ all | ✅ own | | | ✅ all |
| GET | `/api/pipelines/executions/{execution_id}/stream` | ✅ all | ✅ own | | | ✅ all |
| GET | `/api/pipelines/executions/{execution_id}/result` | ✅ all | ✅ own | | | ✅ all |
| POST | `/api/pipelines/executions/{execution_id}/cancel` | | ✅ own | | | ✅ all |
| GET | `/api/pipelines/{pipeline_id}/executions` | ✅ all | ✅ own | | | ✅ all |
| POST | `/api/content/uploads` | | ✅ | | | ✅ |
| GET | `/api/content/` | ✅ | ✅ | | | ✅ |
| GET | `/api/executors/` | ✅ | ✅ | ✅ | ✅ | ✅ |
| GET | `/api/executors/{executor_definition_id}` | ✅ | ✅ | ✅ | ✅ | ✅ |
| GET | `/api/vaults/` | ✅ | ✅ | ✅ | ✅ | ✅ |
| GET | `/api/vaults/{vault_id}` | ✅ | ✅ | ✅ | ✅ | ✅ |
| POST | `/api/vaults/` | | | ✅ | | ✅ |
| PUT | `/api/vaults/{vault_id}` | | | ✅ | | ✅ |
| DELETE | `/api/vaults/{vault_id}` | | | | | ✅ |
| POST | `/api/vaults/{vault_id}/content` | | ✅ | ✅ | | ✅ |
| GET | `/api/vaults/executions/{vault_id}` | ✅ | ✅ | ✅ | ✅ | ✅ |
| GET | `/api/vaults/crawl-checkpoints/{vault_id}` | ✅ | ✅ | ✅ | ✅ | ✅ |

¹ The approver must not be the author of the revision unless `PIPELINE_ALLOW_SELF_APPROVAL=true`. This applies to Admins as well.

`GET /api/auth/me` needs no particular role for delegated tokens. Application tokens always carry a role because
the token check requires one. Every denial is logged as an `authorization.denied` audit event. See
[Operations](11-operations.md) for audit queries.

## Endpoint summary

There are 29 routes: 26 authenticated routes under `/api` and three anonymous probes. Collection routes are listed
in their canonical trailing-slash form; they also answer without it.

| Method | Path | Success | Purpose |
|---|---|---|---|
| GET | `/` | 200 | Service banner (anonymous) |
| GET | `/healthz` | 200 | Liveness probe (anonymous) |
| GET | `/readyz` | 200 / 503 | Readiness probe (anonymous) |
| GET | `/api/auth/me` | 200 | Caller identity, roles and deployment features |
| GET | `/api/health/` | 200 | Detailed dependency health |
| GET | `/api/health/{service_name}` | 200 | Health of one dependency |
| GET | `/api/pipelines/` | 200 | List pipelines (credentials redacted) |
| GET | `/api/pipelines/{pipeline_id_or_name}` | 200 | Get a pipeline by ID or name |
| POST | `/api/pipelines/` | 200 | Create a pipeline, or update it when `id` is supplied |
| POST | `/api/pipelines/{pipeline_id}/approve` | 200 | Approve the current revision |
| DELETE | `/api/pipelines/{pipeline_id}` | 200 | Delete a pipeline |
| POST | `/api/pipelines/{pipeline_id}/execute` | **202** | Accept an execution |
| GET | `/api/pipelines/executions/{execution_id}` | 200 | Execution status and result |
| GET | `/api/pipelines/executions/{execution_id}/stream` | 200 (SSE) | Execution events |
| GET | `/api/pipelines/executions/{execution_id}/result` | 200 | Download the result artifact (`result.json`) |
| POST | `/api/pipelines/executions/{execution_id}/cancel` | **202** | Request cancellation |
| GET | `/api/pipelines/{pipeline_id}/executions` | 200 | Execution history |
| POST | `/api/content/uploads` | **201** | Upload files for executions (multipart) |
| GET | `/api/content/` | 200 | Browse the execution content container |
| GET | `/api/executors/` | 200 | Executor catalog |
| GET | `/api/executors/{executor_definition_id}` | 200 | One executor definition |
| GET | `/api/vaults/` | 200 | List vaults |
| POST | `/api/vaults/` | **201** | Create a vault |
| GET | `/api/vaults/{vault_id}` | 200 | Get a vault |
| PUT | `/api/vaults/{vault_id}` | 200 | Update a vault |
| DELETE | `/api/vaults/{vault_id}` | 200 | Delete a vault, its executions and its crawl checkpoints |
| POST | `/api/vaults/{vault_id}/content` | **201** | Upload files into the vault's source location (multipart) |
| GET | `/api/vaults/executions/{vault_id}` | 200 | Vault (worker) executions |
| GET | `/api/vaults/crawl-checkpoints/{vault_id}` | 200 | Vault crawl checkpoints |

## Pipelines

### Pipeline resource

| Field | Type | Notes |
|---|---|---|
| `id` | string | Generated on create as `<name>_<8 hex>`, lower-cased, with spaces replaced by `_` |
| `name` | string | Unique. 1–200 characters. |
| `description` | string | Up to 4000 characters |
| `yaml` | string | The **current** revision of the pipeline definition (see [Pipeline authoring](06-pipeline-authoring.md)) |
| `nodes`, `edges` | array | Visual layout used by the web UI's pipeline builder |
| `tags` | string[] | |
| `enabled` | bool | A disabled pipeline can't be executed (`409`) |
| `timeout` | int (s) | 1–86400, default 600. Becomes the execution timeout. |
| `version` | string | Free-text version label (≤ 64 characters), stored as sent. Default `1.0`. An update without `version` keeps the stored label. |
| `declared_parameters` | string[] | Read-only. Sorted names of the `${inputs.<name>}` placeholders in the revision that would run: `approved_yaml` when `PIPELINE_APPROVAL_REQUIRED=true` (empty until a revision is approved), otherwise `yaml`. Placeholders in the document's other pipelines (a `pipelines:` list) count too, because they run as [sibling pipelines](#sub-pipelines). Every name is a required `inputs.parameters` entry on [execute](#execution-contract). |
| `revision` | int | Starts at 1. Incremented whenever `yaml` changes. |
| `yaml_sha256` | string | SHA-256 of the current `yaml` |
| `approval_status` | string | `draft` or `approved`. Applies to the **current** revision. |
| `approved_revision`, `approved_yaml`, `approved_yaml_sha256`, `approved_by`, `approved_at` | | Snapshot of the revision approved for execution. It stays in place when a new draft is saved. |
| `created_by`, `updated_by` | string | Entra object IDs |
| `caller` | object | Identity of the last author: `object_id`, `tenant_id`, `client_app_id`, `display_name`, `is_application`, `roles` |
| `created_at`, `updated_at` | ISO 8601 | |

Earlier API versions stored `retries` and `retry_delay`. They're no longer part of the resource: values sent on
save are ignored, and stored values are removed on the next update. Retries of an execution are governed by
`EXECUTION_MAX_ATTEMPTS`.

Literal credentials are rejected on save. Settings whose names denote credentials, such as `api_key`,
`account_key`, `password`, `sas_token`, `connection_string`, `client_secret` or `token`, must hold a reference:
`${keyvault:<secret-name>}` (recommended, resolved from `AZURE_KEY_VAULT_URL` with the workload identity) or
`${ENV_VAR}`. On read, `yaml`, `approved_yaml`, `nodes` and `edges` are returned with any legacy literal
credential values replaced by `***REDACTED***`.

### Revisions and approval

```mermaid
stateDiagram-v2
    [*] --> Draft: POST /api/pipelines/ (revision 1)
    Draft --> Approved: POST /approve {revision} by a different identity
    Approved --> Draft: save with changed YAML (revision + 1)
    note right of Approved
      Executions run approved_yaml (approved_revision)
      even while a newer draft exists
    end note
```

- Saving a pipeline with changed YAML creates a new **draft** revision. The previously approved snapshot
  (`approved_yaml`) remains the one that executes until the new revision is approved.
- Approval names the revision explicitly. Approving anything other than the current revision returns `409`,
  so an approver can't approve a definition they haven't seen.
- With `PIPELINE_APPROVAL_REQUIRED=false`, executions use the current `yaml` and approval is optional.

### List pipelines

`GET /api/pipelines/` returns `200` with an array of [pipeline resources](#pipeline-resource) (credentials redacted).

### Get a pipeline

`GET /api/pipelines/{pipeline_id_or_name}` looks up by ID first and then by name. It returns `200` with the
pipeline, or `404 {"detail": "Pipeline not found"}`.

### Create or update a pipeline

`POST /api/pipelines/` (Author). Without `id`, it creates a pipeline. With `id`, it updates that pipeline.

```http
POST /api/pipelines/ HTTP/1.1
Authorization: Bearer <token>
Content-Type: application/json

{
  "name": "invoice-extraction",
  "description": "Extract invoices",
  "yaml": "pipeline:\n  name: invoice-extraction\n  executors:\n    - id: retrieve\n      type: azure_blob_content_retriever\n ...",
  "tags": ["invoices"],
  "version": "2026.12",
  "enabled": true,
  "timeout": 600
}
```

| Request field | Required | Validation |
|---|---|---|
| `id` | update only | The ID of an existing pipeline. An unknown ID returns `400 Pipeline not found`. |
| `name` | yes | 1–200 characters. On create it must be unique (`400 A pipeline with the name '<name>' already exists.`). |
| `yaml` | yes | Valid YAML. It must define a non-empty `executors` list under `pipeline:`, in a `pipelines:` list, or at the root. Literal credentials are rejected. |
| `description` | no | ≤ 4000 characters |
| `nodes`, `edges`, `tags` | no | Literal credentials in `nodes` are also rejected |
| `version` | no | ≤ 64 characters. Default `1.0` on create; kept when omitted on update. |
| `enabled` | no | default `true` |
| `timeout` | no | 1–86400 seconds, default 600 |

Identity, revision and approval fields such as `revision`, `approved_*` and `created_by` are ignored when supplied.

Response `200` with the saved pipeline (abridged):

```json
{
  "id": "invoice-extraction_bcc7d2e6",
  "name": "invoice-extraction",
  "revision": 1,
  "yaml_sha256": "7c3d62e4d7368eb1674d29eb5c26d074c8a5ef73cf27b0e98a3489f2f19a5f44",
  "approval_status": "draft",
  "approved_revision": null,
  "created_by": "<author-object-id>",
  "updated_by": "<author-object-id>",
  "caller": {
    "object_id": "<author-object-id>",
    "tenant_id": "<tenant-id>",
    "client_app_id": "<web-client-id>",
    "display_name": "author@contoso.example",
    "is_application": false,
    "roles": ["ContentFlow.Author"]
  },
  "version": "2026.12",
  "enabled": true,
  "timeout": 600,
  "declared_parameters": []
}
```

Errors: `400` (invalid YAML, secret policy, duplicate name, unknown `id`), `403`, `404` (authoring disabled), `422`.

```json
{
  "detail": "Credential settings must reference a secret instead of holding a literal value. Use ${keyvault:<secret-name>} (recommended) or ${ENV_VAR}. Offending settings: pipeline.executors[0].settings.blob_storage_account_key"
}
```

### Approve a revision

`POST /api/pipelines/{pipeline_id}/approve` (Approver)

```json
{ "revision": 1 }
```

| Status | Body `detail` | Cause |
|---|---|---|
| 200 | Pipeline with `approval_status: "approved"`, `approved_revision`, `approved_yaml`, `approved_by`, `approved_at` | Approved |
| 403 | `Separation of duties: the author of a revision cannot approve it` | The approver is the last author (`updated_by`, or `created_by` if never updated) |
| 404 | `Pipeline not found` | Unknown pipeline, or authoring disabled |
| 409 | `Revision 2 is not the current revision (1)` | Stale or unknown revision |
| 409 | `Pipeline definition changed without a revision update; save it again` | Stored YAML doesn't match `yaml_sha256` (edited outside the API) |

Approvals and rejected approvals are audited as `pipeline.approved` and `pipeline.approval_rejected`.

### Delete a pipeline

`DELETE /api/pipelines/{pipeline_id}` (Admin) returns `200 {"message": "Pipeline deleted successfully"}`. It returns
`404` if the pipeline doesn't exist, or `409 {"detail": "Pipeline is in use by vaults: ['Invoices']"}` while a vault
references it. Executions of the pipeline aren't deleted. They expire with the execution retention policy.

## Executions

### Execution contract

`POST /api/pipelines/{pipeline_id}/execute` (Operator). The path takes the pipeline **ID**, not its name.

```http
POST /api/pipelines/invoice-extraction_bcc7d2e6/execute HTTP/1.1
Authorization: Bearer <token>
Content-Type: application/json
Idempotency-Key: invoice-001

{
  "inputs": {
    "content": [
      {
        "id": {
          "source_type": "azure_blob",
          "container": "content",
          "path": "inbox/invoice-001.pdf"
        },
        "data": {}
      }
    ],
    "parameters": { "document_type": "invoice" }
  }
}
```

**`inputs.content`** is the list of content items passed to the workflow as its input. It may be empty for
pipelines that discover their own content, for example ones that start with `azure_blob_input_discovery`.
Each item returned by [`POST /api/content/uploads`](#upload-content-for-an-execution), without its `size`, is a
valid content item.

| Rule | Detail |
|---|---|
| Item shape | Only `id` (required object) and `data` (optional object). Other fields return `400 ... unsupported fields`. |
| `id` fields | Only `canonical_id`, `unique_id`, `source_name`, `source_type`, `container`, `path`, `filename` and `metadata` |
| `source_type` | Must be in `EXECUTION_ALLOWED_CONTENT_SOURCE_TYPES` (default `azure_blob`). Defaults to `azure_blob`. |
| `container` | For `azure_blob`, must be in `EXECUTION_ALLOWED_CONTAINERS`. The default is `BLOB_STORAGE_CONTAINER_NAME`, which is `content`. If omitted, the first allowed container is used. |
| `source_name` | For `azure_blob`, always this deployment's storage account (`BLOB_STORAGE_ACCOUNT_NAME`). It may be omitted; if supplied, it must name that account (case-insensitive), otherwise `400 ... source_name must be this deployment's storage account`. Executors therefore never read blobs from an account chosen by the caller. |
| `path` | Non-empty, ≤ 1024 characters, relative (no leading `/`, no `\`, no control characters), and no `..` traversal. It's normalized with POSIX rules. |
| `metadata` | A flat object (no nested objects or arrays) |
| `data` | An object. Keys that look like paths or URLs (`path`, `file`, `dir`, `url`, `uri`, `location`, or any key ending in `path`, `url` or `uri`, at any depth) are rejected, so callers can't redirect executors to local files or arbitrary hosts. |
| Count | ≤ `EXECUTION_MAX_CONTENT_ITEMS` (default 100) |
| Defaults filled in | `canonical_id` (falls back to `path`, then `item-<index>`), `unique_id` (falls back to `canonical_id`), `source_name` (this deployment's storage account for `azure_blob`; `request` for other source types), `filename` (basename of `path`) |

> [!TIP]
> The `azure_blob_content_retriever` executor reads the storage account name from `id.source_name`. The API sets
> it to the deployment's storage account, so you don't need to supply it.

**`inputs.parameters`** fills the `${inputs.<name>}` placeholders in the pipeline definition. A pipeline declares a
parameter simply by referencing it. Names match `[A-Za-z_][A-Za-z0-9_]{0,63}`.

| Rule | Detail |
|---|---|
| Completeness | Every declared parameter is required (`400 Missing required parameters: [...]`). Undeclared parameters are rejected (`400 Parameters not declared by the pipeline: [...]`). |
| Types | String, number or boolean. A value that is the entire placeholder keeps its type. Inside a longer string it's interpolated. |
| Strings | ≤ 1024 characters, no `${`, and no control characters except tab |
| Runtime placeholders | `${execution.id}` and `${execution.pipeline_id}` are replaced when the execution runs, for example `path_template: "results/${execution.id}/"` |

Other rules:

- `inputs` accepts only `content` and `parameters` (`400 Unsupported inputs [...]`).
- `configuration` (per-executor overrides) is **rejected** with `400`. Declare `${inputs.<name>}` parameters in the pipeline instead.
- The definition that runs is the approved snapshot (`approved_yaml`) when `PIPELINE_APPROVAL_REQUIRED=true`,
  otherwise the current `yaml`. The snapshot and its SHA-256 are stored on the execution, so later edits never
  change what an accepted execution runs. The same applies to saved pipelines referenced by
  [sub-pipeline steps](#sub-pipelines).

Checks run in this order. First come authentication (`401`), the Operator role (`403`) and the per-caller rate limit
(`429`). Then: pipeline exists and is allowed (`404`), pipeline enabled (`409 Pipeline is disabled`), no
`configuration` (`400`), approved revision present (`409 Pipeline has no approved revision`), definition and inputs
valid (`400`), saved-pipeline references runnable (`400`), and idempotency (`409`).

### Sub-pipelines

A `subpipeline` step runs another pipeline for each item (see
[Pipeline authoring](06-pipeline-authoring.md#per-item-processing-for_each_content-and-sub-pipelines)). The
API runs these sub-pipelines:

- **Pipelines of the same document.** When the stored YAML has a `pipelines:` list, the pipeline selected by name runs
  and the document's other pipelines are passed along as siblings, so steps can use them with
  `settings.pipeline: <name>`. Inline definitions and a pipeline's own `subpipelines:` list work as well.
  `${inputs.<name>}` placeholders in siblings are parameters of the execution like any other.
- **Saved pipelines.** A step with `settings.pipeline_id: <id>` runs another saved pipeline (the web UI also writes
  `settings.pipeline: <display name>`; with `pipeline_id` present the name is only a label).

  ```yaml
  - id: shared_tagging
    type: subpipeline
    settings:
      pipeline: Shared tagging          # display name
      pipeline_id: shared-tagging_1a2b3c4d
  ```

Saved-pipeline references are resolved when the execution is **accepted**, recursively (references inside the
referenced pipelines, inline definitions, `subpipelines:` lists and siblings), under the same governance as the
executed pipeline. Steps with `enabled: false` are ignored.

| Rule | `400` message (examples) |
|---|---|
| `pipeline_id` is the literal ID of a saved pipeline (no `${...}`, ≤ 255 characters) | `Sub-pipeline step 'shared_tagging': settings.pipeline_id must be the literal id of a saved pipeline` |
| The pipeline exists | `Sub-pipeline step 'shared_tagging' references pipeline '<id>', which does not exist` |
| When `EXECUTION_ALLOWED_PIPELINES` is set, the pipeline's ID or name is on it | `Sub-pipeline step 'shared_tagging' references pipeline '<id>', which is not allowed by EXECUTION_ALLOWED_PIPELINES` |
| The pipeline is enabled | `... references pipeline '<id>' ('Shared tagging'), which is disabled` |
| With `PIPELINE_APPROVAL_REQUIRED=true` it has an approved revision, and `approved_yaml` runs; otherwise the current `yaml` runs | `... which has no approved revision` |
| Its definition is valid | `... whose definition is invalid: <reason>` |
| It declares no `${inputs.*}` parameters (referenced pipelines can't receive parameters) | `... which declares input parameters (${inputs.region}); referenced pipelines cannot receive parameters` |
| It defines the sub-pipelines it uses by name itself (inline or under `subpipelines:`); its own `pipelines:` siblings aren't available | `... which uses sub-pipelines it doesn't define (<names>); ...` |
| References nest at most 5 levels deep | `Sub-pipeline references are nested more than 5 levels deep: <id> -> <id> -> ...` |
| No cycles, including back to the executed pipeline | `Sub-pipeline references form a cycle: <id> -> <id> -> <id>` |

The resolved revisions are frozen on the execution record, and every attempt, including recovery on another
replica, runs exactly those revisions without reading the pipelines again. `${execution.id}` and
`${execution.pipeline_id}` in a referenced pipeline are filled with the values of the execution that runs it. The
status resource lists the frozen references in `subpipelines`:

```json
"subpipelines": [ { "pipeline_id": "shared-tagging_1a2b3c4d", "name": "Shared tagging", "revision": 3 } ]
```

`EXECUTION_ALLOWED_PIPELINES` applies to every referenced pipeline as well as to the pipeline named in the `execute`
path, so an allowlisted pipeline can't be used to run pipelines outside the list.

### 202 Accepted

```http
HTTP/1.1 202 Accepted
Location: /api/pipelines/executions/exec_57e26e154fc67dabc514d4da
Retry-After: 5
X-Correlation-ID: 8f0e7d5da36a47f6b2e8482381be5bee
Content-Type: application/json

{
  "execution_id": "exec_57e26e154fc67dabc514d4da",
  "status": "pending",
  "status_url": "/api/pipelines/executions/exec_57e26e154fc67dabc514d4da",
  "stream_url": "/api/pipelines/executions/exec_57e26e154fc67dabc514d4da/stream",
  "cancel_url": "/api/pipelines/executions/exec_57e26e154fc67dabc514d4da/cancel",
  "pipeline_revision": 1,
  "idempotent_replay": false,
  "message": "Pipeline execution accepted with ID: exec_57e26e154fc67dabc514d4da"
}
```

`Location` and the `*_url` fields are paths relative to the API host. `Retry-After` is
`EXECUTION_RETRY_AFTER_SECONDS` (default 5).

### Idempotency-Key

Send an `Idempotency-Key` header (≤ 200 characters) to make retries safe:

- The execution ID is derived from `SHA-256(caller object ID | pipeline ID | key)`, so keys are scoped per caller and per pipeline.
- Repeating the request with the same key and the same normalized inputs returns `202` with the **same**
  `execution_id` and `idempotent_replay: true`. No new execution is created.
- Reusing the key with different inputs returns `409 {"detail": "Idempotency-Key was already used for a different request"}`.
- A key stays bound to its execution for as long as the execution record exists (`EXECUTION_RETENTION_DAYS`, default 90 days).

Without the header, each request creates a new execution with a random ID.

### Poll the execution status

`GET /api/pipelines/executions/{execution_id}` (Reader: any execution; Operator: own executions). While the
execution isn't terminal, the response includes `Retry-After`.

| Field | Description |
|---|---|
| `id`, `pipeline_id`, `pipeline_name` | |
| `status` | `pending`, `running`, `completed`, `failed` or `cancelled`. The last three are terminal. |
| `inputs` | Normalized inputs, as stored |
| `pipeline_revision`, `pipeline_yaml_sha256` | The exact revision that runs |
| `subpipelines` | Saved pipelines referenced by [sub-pipeline steps](#sub-pipelines) and the revisions frozen for this execution: `pipeline_id`, `name`, `revision`. Empty when there are none. |
| `idempotency_key`, `caller`, `created_by` | Request identity |
| `attempts`, `max_attempts` | Claim attempts by runners. `max_attempts` = `EXECUTION_MAX_ATTEMPTS` (default 3). |
| `lease_owner`, `lease_expires_at`, `heartbeat_at` | Which replica is running the job, and its lease (epoch seconds) |
| `cancel_requested`, `cancel_requested_by` | |
| `timeout_seconds` | The pipeline's `timeout` |
| `queued_at`, `started_at`, `completed_at`, `duration_seconds` | |
| `error` | Redacted error message for `failed` and `cancelled` executions |
| `executor_outputs` | Per executor: `status` (`running`, `completed` or `failed`), bounded `data`, `error` and `timestamp` |
| `events`, `event_count`, `events_truncated` | The first `EXECUTION_MAX_EVENTS` (300) events. Each event's `data` is bounded to `EXECUTION_EVENT_MAX_BYTES` (16 KiB). |
| `outputs` | When `completed`: `content_count`, plus `content` (inline result) if the result payload is ≤ `EXECUTION_INLINE_RESULT_MAX_BYTES` (256 KiB), otherwise `content_truncated: true` |
| `result_artifact` | When `completed`: an immutable result descriptor (see below) |

The internal fields `pipeline_snapshot`, `subpipeline_snapshots` and `request_sha256` are returned neither by this
endpoint nor by [execution history](#execution-history).

```json
{
  "id": "exec_57e26e154fc67dabc514d4da",
  "pipeline_id": "invoice-extraction_bcc7d2e6",
  "pipeline_name": "invoice-extraction",
  "status": "completed",
  "pipeline_revision": 1,
  "attempts": 1,
  "max_attempts": 3,
  "queued_at": "2026-12-11T15:06:37.232561+00:00",
  "started_at": "2026-12-11T15:06:37.910000+00:00",
  "completed_at": "2026-12-11T15:06:52.400000+00:00",
  "duration_seconds": 14.49,
  "error": null,
  "outputs": {
    "content_count": 1,
    "content": [ { "id": { "canonical_id": "inbox/invoice-001.pdf", "...": "..." }, "data": { "...": "..." } } ]
  },
  "result_artifact": {
    "url": "https://<storage-account>.blob.core.windows.net/content/executions/exec_57e26e154fc67dabc514d4da/result.json",
    "container": "content",
    "blob_path": "executions/exec_57e26e154fc67dabc514d4da/result.json",
    "etag": "\"0x8DC...\"",
    "version_id": null,
    "size_bytes": 18234,
    "sha256": "<sha256-of-payload>",
    "content_type": "application/json",
    "created_at": "2026-12-11T15:06:52.390000+00:00",
    "reused": false
  },
  "executor_outputs": {
    "retrieve": { "executor_id": "retrieve", "status": "completed", "timestamp": "...", "data": { "...": "..." }, "error": null }
  },
  "event_count": 9,
  "events_truncated": false
}
```

### Result artifact

When an execution completes, the runner writes the full result **once** to
`<EXECUTION_RESULT_CONTAINER>/<EXECUTION_RESULT_PREFIX>/<execution_id>/result.json`. By default that's
`content/executions/<execution_id>/result.json`. Overwrite is disabled. If a replayed attempt finds the blob
already there, it adopts it (`reused: true`) instead of replacing it, so a committed result never changes.
The payload is:

```json
{ "execution_id": "exec_…", "pipeline_id": "…", "pipeline_revision": 1, "content": [ /* output content items */ ] }
```

Download the artifact through the API with `GET /api/pipelines/executions/{execution_id}/result` (Reader: any
execution; Operator: own executions). The API streams the stored blob with its workload identity, so callers need
no storage permissions or network access to the storage account:

```http
GET /api/pipelines/executions/exec_57e26e154fc67dabc514d4da/result HTTP/1.1
Authorization: Bearer <token>
```

```http
HTTP/1.1 200 OK
Content-Type: application/json
Content-Disposition: attachment; filename="exec_57e26e154fc67dabc514d4da-result.json"

{ "execution_id": "exec_57e26e154fc67dabc514d4da", "pipeline_id": "…", "pipeline_revision": 1, "content": [ … ] }
```

| Status | Body `detail` | Cause |
|---|---|---|
| 404 | `Execution not found` | Unknown ID, or an Operator asking for another caller's execution |
| 404 | `Execution has no result artifact` | The execution isn't `completed` (or ran without an artifact writer) |
| 404 | `Result artifact not found` | The blob no longer exists, for example after retention cleanup |

You can also read the blob directly with Azure Storage RBAC. That needs **Storage Blob Data Reader** on the
account or container, and network access to the storage account (in private mode, from inside the network).
Use `sha256` to verify integrity. Blobs under `executions/` and the execution records are deleted after
`EXECUTION_RETENTION_DAYS` days (90 by default; 0 keeps them).

### Execution lifecycle and durability

```mermaid
stateDiagram-v2
    [*] --> pending: 202 Accepted
    pending --> running: a replica claims it (lease)
    pending --> cancelled: cancel
    running --> completed: result written
    running --> failed: workflow error / timeout / max attempts
    running --> cancelled: cancel observed on heartbeat
    running --> pending: graceful shutdown (released, attempt not consumed)
    running --> running: lease expired, another replica recovers it (attempt + 1)
```

- Each API replica runs one runner. It claims up to `EXECUTION_RUNNER_CONCURRENCY` (4) executions at a time,
  polling every `EXECUTION_POLL_INTERVAL_SECONDS` (2 s), and it's woken immediately when an execution is accepted on the same replica.
- A claim is a conditional Cosmos DB patch. It succeeds only for a `pending` job, or a `running` job whose lease
  expired, so exactly one replica wins. Leases last `EXECUTION_LEASE_SECONDS` (60 s) and are renewed every third of that.
  All writes (events, outputs, terminal state) are fenced on lease ownership.
- If a replica dies, its leases expire and another replica recovers the job. The recovery records an
  `execution_recovered` event. After `max_attempts` claims, the job fails with `Execution abandoned after N attempts`.
- On shutdown or scale-in, a replica stops claiming, drains for `EXECUTION_DRAIN_SECONDS` (240 s; the container
  termination grace period is 300 s), and returns unfinished jobs to `pending` without consuming an attempt.
- A job that runs longer than the pipeline's `timeout` fails with `Execution timed out after <n> seconds`.

For runbooks and monitoring, see [Operations](11-operations.md). For the architecture rationale, see [Architecture](02-architecture.md).

### Stream execution events (SSE)

`GET /api/pipelines/executions/{execution_id}/stream` (Reader: any execution; Operator: own executions) returns
`text/event-stream`. Every stored event is sent once as a `data:` line holding a JSON object, and the stream
ends when the execution reaches a terminal state.

```text
data: {"event_type":"execution_started","executor_id":null,"timestamp":"2026-12-11T15:06:37.95+00:00","data":{"owner":"api-…:1:ab12cd34","attempt":1},"error":null,"additional_info":null,"status":null}

data: {"event_type":"executor_invoked","executor_id":"retrieve","timestamp":"…","data":null,"error":null,"additional_info":null,"status":null}

data: {"event_type":"executor_completed","executor_id":"retrieve","timestamp":"…","data":{…},"error":null,"additional_info":null,"status":null}
```

- Events come from Cosmos DB, polled once a second, so any replica can serve the stream for any execution.
- The runner emits `execution_started`, `execution_recovered` and `execution_released`. Workflow events come
  from Microsoft Agent Framework, for example `executor_invoked`, `executor_completed`, `executor_failed` and `output`.
  On a stream failure the server sends `{"event_type":"error","error":"Stream error",...}` and closes the stream.
- Events have no SSE `id`. A reconnect replays from the first event. Streams close after one hour.
- Browsers can't use `EventSource` because it can't send an `Authorization` header. Read the stream with an
  authenticated `fetch`, as the web UI does ([`streamExecutionEvents`](../contentflow-web/src/lib/api/pipelinesApi.ts)).
- Only the first `EXECUTION_MAX_EVENTS` events are stored. Polling status remains the reliable way to get the result.

### Cancel an execution

`POST /api/pipelines/executions/{execution_id}/cancel` (Operator: own executions; Admin: any). No body.

| Status | Body | Meaning |
|---|---|---|
| 202 | `{"message": "Execution cancelled", "status": "cancelled"}` | A pending job was cancelled immediately |
| 202 | `{"message": "Execution cancelling", "status": "cancelling"}` | A running job was flagged. The owning replica stops it at its next heartbeat (≤ lease/3, about 20 s) and finalizes it as `cancelled` with `error: "Cancelled by request"`. |
| 404 | `Execution not found` | Unknown ID, or not the caller's execution |
| 409 | `Execution already completed` | Already terminal |

### Execution history

`GET /api/pipelines/{pipeline_id}/executions?limit=20` (`limit` 1–100, default 20). Results are newest first.
Readers see all executions of the pipeline. Operators see only their own. Each item has the same fields as
[the status resource](#poll-the-execution-status); `pipeline_snapshot`, `subpipeline_snapshots` and `request_sha256` are omitted.

## Content

The content routes let callers supply documents for executions without access to the storage account. Files are
stored in the **execution content container**: the first entry of `EXECUTION_ALLOWED_CONTAINERS` (default
`BLOB_STORAGE_CONTAINER_NAME`, which is `content`) in the deployment's storage account (`BLOB_STORAGE_ACCOUNT_NAME`).
The API reads and writes the blobs with its workload identity.

### Upload content for an execution

`POST /api/content/uploads` (Operator). The body is `multipart/form-data` with one or more parts named `files`.

```bash
curl -sS -X POST "$API/content/uploads" -H "Authorization: Bearer $OPERATOR_TOKEN" \
  -F "files=@./invoice-001.pdf" -F "files=@./invoice-002.pdf"
```

Response `201 Created`:

```json
{
  "items": [
    {
      "id": {
        "source_type": "azure_blob",
        "container": "content",
        "path": "uploads/<caller-object-id>/0b6f1d7e-3c1a-4c55-9a8e-2f0d5f1e7a41/invoice-001.pdf",
        "filename": "invoice-001.pdf"
      },
      "size": 48213
    }
  ]
}
```

Each item without `size` can be passed unchanged in [`inputs.content`](#execution-contract).

| Rule | Detail |
|---|---|
| Location | `uploads/<caller-object-id>/<uuid4>/<file-name>` in the execution content container. Every file gets its own UUID folder. Blob metadata `uploaded_by` holds the caller's object ID. |
| No overwrite | Blobs are committed with `If-None-Match: *`; an existing blob is never replaced |
| File name | Reduced to a safe base name: directory components (`/` and `\`) are dropped, control characters removed, characters other than letters, digits, space and `.-_()[]+,=@` replaced by `_`, leading and trailing dots and spaces removed, and the name limited to 200 characters (the extension is kept). A name with nothing usable left (for example `..`) is rejected. |
| Content type | From the file extension; otherwise the part's `Content-Type`; otherwise `application/octet-stream` |
| Streaming | The body is parsed as it arrives and written to Blob Storage in 4 MiB blocks. Files aren't buffered in memory or on disk, and the general `MAX_REQUEST_BODY_BYTES` limit doesn't apply; the [upload limits](#upload-limits) do. |
| All or nothing | Any invalid, oversized or conflicting file rejects the whole request, and files already stored by the request are deleted |

| Status | Body `detail` (examples) | Cause |
|---|---|---|
| 400 | `No files in the request; send one or more 'files' parts` | No file parts |
| 400 | `Unexpected form field 'note'; send each file as a 'files' part` | A part that isn't a `files` file part |
| 400 | `Too many files: at most 20 files per request` | More than `UPLOAD_MAX_FILES` parts |
| 400 | `..: Invalid file name` | A file name with nothing usable left |
| 400 | `Malformed multipart body`, `Incomplete multipart body` | Unparsable or truncated body |
| 409 | `Upload target unavailable: Container 'content' does not exist` | The content container is missing |
| 413 | `big.iso: File exceeds the upload limit of 104857600 bytes` | A file larger than `UPLOAD_MAX_FILE_BYTES` |
| 413 | `Request exceeds the upload limits (20 files of at most 104857600 bytes each)` | `Content-Length` or streamed size above the request limit |
| 415 | `Content-Type must be multipart/form-data` | Another content type |
| 503 | `Content storage is not configured` | `BLOB_STORAGE_ACCOUNT_NAME` isn't set |

Successful and rejected uploads are audited as `content.uploaded` (outcome `success` or `failure`) with the
container, file count, total bytes and blob paths.

### List content

`GET /api/content/?prefix=<prefix>&limit=<n>` (Reader or Operator) lists committed blobs in the execution content
container in name order. The web UI uses it to pick documents for an execution.

| Parameter | Rule |
|---|---|
| `prefix` | Optional blob name prefix, for example `uploads/` or `inbox/2026/`. Relative (no leading `/`), no `\`, no control characters, no `.` or `..` segments, ≤ 1024 characters (`400` otherwise). |
| `limit` | 1–500, default 100 (`422` outside the range) |

Result artifacts (`<EXECUTION_RESULT_PREFIX>/`, by default `executions/`) are excluded when they live in the same
container. Other containers are never listed. Readers and Operators see every blob in the container, including
files uploaded by other callers.

```json
{
  "items": [
    {
      "container": "content",
      "path": "inbox/invoice-001.pdf",
      "size": 48213,
      "last_modified": "2026-12-11T15:00:12+00:00",
      "content_type": "application/pdf"
    }
  ],
  "truncated": false
}
```

`truncated` is `true` when more matching blobs exist than `limit` (narrow the `prefix` to see them). A listing also
stops, with `truncated: true`, after scanning 10,000 blobs.

### Upload limits

Both upload routes ([execution content](#upload-content-for-an-execution) and
[vault content](#upload-content-into-a-vault)) enforce these limits while streaming. They're environment-only settings.

| Setting | Default | Limit |
|---|---|---|
| `UPLOAD_MAX_FILE_BYTES` | `104857600` (100 MiB) | Size of each file |
| `UPLOAD_MAX_FILES` | `20` | File parts per request |

A request whose `Content-Length`, or streamed size, exceeds `UPLOAD_MAX_FILES × (UPLOAD_MAX_FILE_BYTES + 16 KiB) + 16 KiB`
is rejected with `413` without reading further. `GET /api/auth/me` returns the effective limits so clients can
check files before uploading.

## Executor catalog

The catalog is loaded from [`contentflow-lib/executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml) into
the `executor_catalog` Cosmos DB container at API startup. A definition is inserted, or replaced when its
`version` changes. For the executors themselves, see the [Executor reference](07-executor-reference.md).

- `GET /api/executors/` returns `200` with an array of definitions.
- `GET /api/executors/{executor_definition_id}` returns `200` with one definition, or `404 {"detail": "Executor definition not found in catalog"}`.

```json
{
  "id": "azure_blob_output",
  "name": "Azure Blob Output",
  "description": "Write content entries as JSON files to Azure Blob Storage",
  "module_path": "contentflow.executors.azure_blob_output_executor",
  "class_name": "AzureBlobOutputExecutor",
  "category": "output",
  "version": "1.0",
  "tags": ["output", "storage", "azure", "blob", "archive", "backup"],
  "settings_schema": {
    "storage_account_name": { "type": "string", "title": "Storage Account Name", "description": "Azure Storage account name", "required": true, "default": null, "ui_component": "input" },
    "container_name": { "type": "string", "title": "Container Name", "description": "Target blob container name", "required": true, "default": null, "ui_component": "input" }
  },
  "ui_metadata": { "icon": "cloud-upload", "description_short": "Write to Blob Storage", "description_long": "Writes content entries as JSON files to Azure Blob Storage …" },
  "synced_at": "2026-12-11T10:00:00+00:00",
  "created_at": "…",
  "updated_at": "…"
}
```

Each `settings_schema` entry has `type`, `title` and optionally `description`, `placeholder`, `required`,
`default` (a string, number, boolean or list), `ui_component`, `options`, `min`, `max` and `increment`. The catalog is cached per API service
instance for up to 10 minutes.

## Vaults

A vault binds a pipeline to continuous, worker-driven processing: discovery, queueing and per-batch execution.
For the concept and lifecycle, see [Worker and vaults](10-worker-and-vaults.md). These routes exist only when
`FEATURE_VAULTS_ENABLED=true` (deployment profile `full`).

### Vault resource

| Field | Type | Notes |
|---|---|---|
| `id` | string (UUID) | Generated |
| `name` | string | Unique, 1–100 characters |
| `description` | string | ≤ 500 characters |
| `pipeline_id`, `pipeline_name` | string | The pipeline the worker runs. The name is copied from the pipeline at creation. |
| `tags` | string[] | |
| `save_execution_output` | bool | `true` stores full output content in the vault execution record; `false` (default) stores only content identifiers |
| `enabled` | bool | Only enabled vaults are scheduled by the worker |
| `created_by`, `created_by_name` | string | Object ID and display name of the caller who created the vault. Set by the API; ignored when supplied. |
| `updated_by`, `updated_by_name` | string | Object ID and display name of the caller who last created or updated the vault |
| `created_at`, `updated_at` | ISO 8601 | |

### List, get, create, update, delete

`GET /api/vaults/?search=<text>&tags=<tag1>,<tag2>` filters by a case-insensitive substring of the name or
description, and by any of the tags. Results are ordered by `created_at` descending.

`GET /api/vaults/{vault_id}` returns `200` with the vault, or `404 {"detail": "Vault <id> not found"}`.

`POST /api/vaults/` (Author) returns `201 Created`:

```json
{
  "name": "Invoices",
  "description": "Supplier invoices",
  "pipeline_id": "invoice-extraction_bcc7d2e6",
  "tags": ["finance"],
  "save_execution_output": false,
  "enabled": true
}
```

```json
{
  "id": "195ff154-e468-489f-b7e8-8e5912947fae",
  "name": "Invoices",
  "description": "Supplier invoices",
  "pipeline_id": "invoice-extraction_bcc7d2e6",
  "pipeline_name": "invoice-extraction",
  "tags": ["finance"],
  "save_execution_output": false,
  "created_by": "<author-object-id>",
  "created_by_name": "author@contoso.example",
  "updated_by": "<author-object-id>",
  "updated_by_name": "author@contoso.example",
  "enabled": true,
  "created_at": "2026-12-11T15:06:37.266184+00:00",
  "updated_at": "2026-12-11T15:06:37.266188+00:00"
}
```

| Status | Body `detail` | Cause |
|---|---|---|
| 400 | `Validation error creating vault: A vault with the name 'Invoices' already exists.` | Duplicate name |
| 404 | `Pipeline <pipeline_id> not found` | Unknown `pipeline_id` |
| 422 | Field errors | Missing or empty `name` or `pipeline_id`, or values out of range |

`PUT /api/vaults/{vault_id}` (Author) is a partial update. Any of `name`, `description`, `tags`,
`save_execution_output` and `enabled` can be sent, and `null` values are ignored. The pipeline of a vault can't be
changed. The caller is recorded in `updated_by` and `updated_by_name`.

`DELETE /api/vaults/{vault_id}` (Admin) returns `200 {"message": "Vault deleted successfully"}`. It also deletes the
vault's execution records and crawl checkpoints, but not the processed content or outputs in storage.

### Upload content into a vault

`POST /api/vaults/{vault_id}/content` (Author or Operator) uploads files into the location the vault's pipeline
discovers content from. The worker picks them up on its next crawl. The body is `multipart/form-data` with one or
more `files` parts.

```bash
curl -sS -X POST "$API/vaults/$VAULT_ID/content" -H "Authorization: Bearer $OPERATOR_TOKEN" \
  -F "files=@./invoice-001.pdf" -F "files=@./invoice-002.pdf"
```

The target is resolved from the revision the worker runs (`approved_yaml` when `PIPELINE_APPROVAL_REQUIRED=true`,
otherwise `yaml`): the **first** `azure_blob_input_discovery` executor's `blob_container_name`, under its `prefix`
(or the container root). Its `blob_storage_account` must resolve, after `${ENV_VAR}` substitution, to this
deployment's `BLOB_STORAGE_ACCOUNT_NAME`; vaults that read from other accounts can't be uploaded to through the API.
File names are sanitized as for [execution uploads](#upload-content-for-an-execution) and stored as
`<prefix>/<file-name>`, never overwriting an existing blob.

Response `201 Created`. Problems with individual files are reported per file in `failed` (with an HTTP-style
`status`: `400` invalid name, `409` a blob with that name already exists, `413` larger than
`UPLOAD_MAX_FILE_BYTES`) while the other files are stored:

```json
{
  "vault_id": "195ff154-e468-489f-b7e8-8e5912947fae",
  "uploaded": [
    { "container": "invoices", "path": "incoming/invoice-001.pdf", "size": 48213 }
  ],
  "failed": [
    { "filename": "invoice-002.pdf", "error": "A file with this name already exists", "status": 409 }
  ]
}
```

| Status | Body `detail` (examples) | Cause |
|---|---|---|
| 400 | `The vault's source is not in this deployment's storage account; upload content to that account directly` | `blob_storage_account` resolves to another account or can't be resolved |
| 400 | `The vault's pipeline has no azure_blob_input_discovery executor to upload content into` | No discovery executor |
| 400 | `The vault's source container is not a valid container name`, `The vault's source prefix is not a valid blob path` | Invalid or unresolvable container or prefix |
| 400, 409, 413, 415 | As for [execution uploads](#upload-content-for-an-execution) | Request-level problems (no files, too many files, malformed body, missing container, request too large). Files already stored by the request are deleted. |
| 404 | `Vault <id> not found`, `Pipeline <id> of the vault not found` | Unknown vault, or its pipeline was deleted |
| 409 | `The vault's pipeline has no approved revision` | Approval is required and no revision is approved |

Uploads are audited as `vault.content_uploaded` with the vault ID, container, counts of uploaded and failed files,
total bytes and blob paths.

### Vault executions and crawl checkpoints

`GET /api/vaults/executions/{vault_id}?start_date=<iso>&end_date=<iso>` returns the worker's execution records
for the vault from the `vault_executions` container. A record matches `start_date` when it was created or last
updated at or after it; `end_date` filters on `created_at` and applies only when `start_date` is also supplied.

`status` is `pending`, `running`, `completed`, `failed` or `skipped`. A `skipped` record means the worker didn't
run the vault's pipeline and carries `skip_reason`, a `status_message` that explains what to fix, `occurrences`
(how often the condition was seen) and `last_checked_at`. `pipeline_revision` is the revision the worker ran (the
approved revision when approval is required). When the pipeline uses
[saved-pipeline references](#sub-pipelines), `subpipeline_revisions` maps each referenced pipeline ID to the
revision the worker ran. See [Skipped pipelines](10-worker-and-vaults.md#skipped-pipelines) for the skip reasons.

```json
[
  {
    "id": "exec_3fa85f6457b1",
    "pipeline_id": "invoice-extraction_bcc7d2e6",
    "pipeline_name": "invoice-extraction",
    "vault_id": "195ff154-e468-489f-b7e8-8e5912947fae",
    "status": "completed",
    "status_message": "Execution completed",
    "task_id": "task_9b1c2d3e4f50",
    "source_worker_id": "InputSourceWorker-0",
    "processing_worker_id": "ContentProcessingWorker-2",
    "created_by": "InputSourceWorker-0",
    "error": null,
    "executor_outputs": {},
    "events": [],
    "started_at": "2026-12-11T15:10:02.120000+00:00",
    "completed_at": "2026-12-11T15:10:41.870000+00:00",
    "content": [ { "canonical_id": "https://<storage-account>.blob.core.windows.net/content/invoices/inv-001.pdf", "...": "..." } ],
    "number_of_items": 1,
    "created_at": "2026-12-11T15:10:00.010000+00:00",
    "updated_at": "2026-12-11T15:10:41.880000+00:00"
  }
]
```

`GET /api/vaults/crawl-checkpoints/{vault_id}` returns the input executor's incremental-crawl checkpoints:

```json
[
  {
    "id": "invoice-extraction_bcc7d2e6_discover",
    "pipeline_id": "invoice-extraction_bcc7d2e6",
    "vault_id": "195ff154-e468-489f-b7e8-8e5912947fae",
    "executor_id": "discover",
    "checkpoint_timestamp": "2026-12-11T15:10:00.000000+00:00",
    "worker_id": "InputSourceWorker-0"
  }
]
```

## Health and identity

### Probes (anonymous)

| Route | Response | Use |
|---|---|---|
| `GET /` | `{"service": "ContentFlow API"}` | Banner |
| `GET /healthz` | `200 {"status": "ok"}` | Liveness and startup probe: the process is serving requests |
| `GET /readyz` | `200 {"status": "ready"}` or `503 {"status": "not_ready"}` | Readiness probe: Cosmos DB client initialized and, when `EXECUTION_RUNNER_ENABLED=true`, the runner loop alive |

### Detailed health (Reader)

`GET /api/health/` checks App Configuration, Cosmos DB, Blob Storage, the Storage queue and the worker's status
endpoint (`WORKER_ENGINE_API_ENDPOINT/status`) concurrently. The overall `status` is `connected` when every check
connects, `error` when every check fails, and `degraded` otherwise. `GET /api/health/{service_name}` checks one of
`cosmos_db`, `storage_queue`, `app_config`, `blob_storage` or `worker`. If the check itself throws, they return
`503 {"detail": "Health check failed"}` or `503 {"detail": "Service health check failed"}`. Because these responses reveal internal topology, they require the Reader role.

```json
{
  "status": "degraded",
  "checked_at": "2026-12-11T15:20:00+00:00",
  "summary": { "connected": 4, "error": 1, "total": 5 },
  "services": {
    "cosmos_db": {
      "name": "cosmos_db", "status": "connected", "message": "…", "error": null,
      "details": { "...": "..." }, "response_time_ms": 42,
      "last_checked": "2026-12-11T15:20:00+00:00", "endpoint": "https://<cosmos-account>.documents.azure.com:443/"
    },
    "worker": { "name": "worker", "status": "error", "message": "…", "last_checked": "…" }
  }
}
```

### Caller identity

`GET /api/auth/me` returns the authenticated caller, the deployment's governance flags and its request limits.
The web UI uses it to hide actions the API would reject and to check files before uploading them.

```json
{
  "object_id": "<object-id>",
  "tenant_id": "<tenant-id>",
  "client_app_id": "<client-app-id>",
  "display_name": "operator@contoso.example",
  "is_application": false,
  "roles": ["ContentFlow.Operator"],
  "features": {
    "vaults": true,
    "pipeline_authoring": true,
    "pipeline_approval_required": true,
    "self_approval_allowed": false
  },
  "limits": {
    "upload_max_file_bytes": 104857600,
    "upload_max_files": 20,
    "execution_max_content_items": 100
  }
}
```

## Errors

### Status codes

| Status | When |
|---|---|
| 200 / 201 / 202 | Success. `201` for vault creation and uploads; `202` for execute and cancel. |
| 400 | Invalid pipeline definition, secret policy violation, invalid execution inputs, duplicate name, invalid upload request or vault upload source |
| 401 | Missing, malformed, expired or otherwise invalid token. The response includes `WWW-Authenticate: Bearer error="invalid_token", error_description="<reason>"`, or `error="invalid_request"` when no token was sent. |
| 403 | Valid token without the required role (`Insufficient permissions`), unapproved client application, missing scope, application token without a role, or separation-of-duties violation |
| 404 | Unknown resource (including an item route called with a trailing slash), an execution that belongs to another Operator, a missing result artifact, a disabled feature, or a pipeline outside `EXECUTION_ALLOWED_PIPELINES` |
| 409 | Stale approval revision, pipeline disabled or not approved, `Idempotency-Key` conflict, cancelling a terminal execution, deleting a pipeline that's in use, missing upload container |
| 413 | Body larger than `MAX_REQUEST_BODY_BYTES` (2 MiB), or an upload above the [upload limits](#upload-limits) |
| 415 | An upload that isn't `multipart/form-data` |
| 422 | Request body or parameter validation failed |
| 429 | Rate limit exceeded. `Retry-After` gives the seconds until the current one-minute window ends. |
| 500 | Unhandled error. The body is generic. |
| 503 | Token signing keys unavailable (`Token validation unavailable`), health check failure, `/readyz` not ready, authentication disabled outside development, or `Content storage is not configured` |

### Error bodies

Errors raised by the API use FastAPI's shape:

```json
{ "detail": "Pipeline has no approved revision" }
```

Validation errors (`422`) list field locations and messages only. Submitted values are never echoed:

```json
{ "detail": [ { "loc": ["body", "name"], "msg": "Field required", "type": "missing" } ] }
```

Unhandled errors (`500`) never include exception details:

```json
{ "detail": "Internal server error", "correlation_id": "0de57d61eab844d49861f6e92eff85a5" }
```

Some handled failures, such as vault operations, return `500 {"detail": "Failed to <action>"}` without a
`correlation_id` in the body.

### Correlation IDs

Every response from the application carries a fresh `X-Correlation-ID` header (32 hex characters). The header is
exposed to browsers through CORS. Unhandled errors are logged with the same ID, so you can search Application
Insights for it. An inbound `X-Request-ID` header is allowed by CORS but isn't used as the correlation ID. Responses
generated by Container Apps authentication don't carry the header.

## Limits, rate limiting, CORS and response headers

| Control | Default | Setting | Notes |
|---|---|---|---|
| Request body size | 2 MiB | `MAX_REQUEST_BODY_BYTES` | Checked against `Content-Length` and the streamed body. Returns `413`. Doesn't apply to the two upload routes, which enforce the upload limits instead. |
| Upload file size | 100 MiB | `UPLOAD_MAX_FILE_BYTES` | Per file, on `POST /api/content/uploads` and `POST /api/vaults/{vault_id}/content`. Returns `413` (or a `failed` entry for vault uploads). |
| Files per upload request | 20 | `UPLOAD_MAX_FILES` | Returns `400` |
| General request rate | 300 per minute per caller | `RATE_LIMIT_PER_MINUTE` | Every authenticated `/api` request counts, per caller object ID, fixed one-minute window, **per replica**. Returns `429` with `Retry-After`. `0` disables the limit. |
| Execute requests | 30 per minute per caller | `RATE_LIMIT_EXECUTE_PER_MINUTE` | In addition to the general limit. Per caller object ID, fixed one-minute window, **per replica**. Returns `429` with `Retry-After`. |
| Failed authentications | 30 per minute per client IP | `RATE_LIMIT_AUTH_FAILURES_PER_MINUTE` | Per replica. The IP is the last `X-Forwarded-For` hop. |
| Content items per execution | 100 | `EXECUTION_MAX_CONTENT_ITEMS` | |
| Parameter string length | 1024 characters | – | |
| Blob path length | 1024 characters | – | |
| `Idempotency-Key` length | 200 characters | – | |
| Execution history page size | 1–100 (default 20) | – | |
| Content listing page size | 1–500 (default 100) | – | `truncated: true` when more blobs match |
| Stored events per execution | 300 | `EXECUTION_MAX_EVENTS` | `events_truncated: true` after that |
| Event data size | 16 KiB | `EXECUTION_EVENT_MAX_BYTES` | Larger data is replaced by `{"truncated": true, "size_bytes": …, "note": …}` |
| Inline result size | 256 KiB | `EXECUTION_INLINE_RESULT_MAX_BYTES` | Larger results are available only in the result artifact |
| SSE stream lifetime | 1 hour | – | |

Rate limits are kept in memory per replica. With N replicas, the effective limits are up to N times the configured
values. Use Azure API Management or Azure Front Door if you need a global limit. All limits in this table are
[environment-only settings](#settings-that-only-environment-variables-can-set).

### CORS

CORS is an explicit allowlist (`CORS_ALLOW_ORIGINS`). With no origins configured, the API emits no CORS headers and
browsers block cross-origin calls. A `*` entry is dropped. In Azure, the allowlist is the web app origin plus
`API_ADDITIONAL_CORS_ORIGINS`, and the same policy is set on the Container Apps ingress.

| Header | Value |
|---|---|
| Allowed methods | `GET, POST, PUT, DELETE, OPTIONS` |
| Allowed request headers | `Authorization, Content-Type, Idempotency-Key, X-Request-ID` |
| Exposed response headers | `Location, Retry-After, X-Correlation-ID` |
| Credentials | Not allowed (`CORS_ALLOW_CREDENTIALS=false`). Tokens are sent as bearer headers, not cookies. |
| Preflight cache | 600 s |

### Security headers

Every application response includes `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: no-referrer`, `Strict-Transport-Security: max-age=31536000; includeSubDomains`,
`Cache-Control: no-store` and, except for the development documentation pages,
`Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`.

## End-to-end examples

These examples use these shell variables:

```bash
export API="$(azd env get-value API_ENDPOINT)/api"          # https://<api-host>/api
export API_CLIENT_ID="$(azd env get-value ENTRA_API_CLIENT_ID)"
export TENANT_ID="$(azd env get-value ENTRA_TENANT_ID)"
export STORAGE_ACCOUNT="$(azd env get-value STORAGE_ACCOUNT_NAME)"
```

In private mode the API is reachable only from inside the network, for example from the jumpbox or a peered
network. See the [Deployment guide](03-deployment-guide.md).

### Obtain a token

#### Workload (client credentials with MSAL Python)

One-time setup by an administrator:

1. Register an application for the workload. Use a certificate credential, or prefer a managed identity (next section) for Azure-hosted workloads.
2. Assign it an app role on the API's service principal, typically `ContentFlow.Operator`:

   ```bash
   API_SP_ID=$(az ad sp show --id "$API_CLIENT_ID" --query id -o tsv)
   WORKLOAD_SP_ID=$(az ad sp show --id "<workload-client-id>" --query id -o tsv)
   az rest --method POST \
     --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$API_SP_ID/appRoleAssignedTo" \
     --body "{\"principalId\": \"$WORKLOAD_SP_ID\", \"resourceId\": \"$API_SP_ID\", \"appRoleId\": \"58e0c369-22f9-450b-8276-0f4bb420d269\"}"
   ```

3. Approve the client application: `azd env set AUTH_ALLOWED_CLIENT_APP_IDS "<workload-client-id>"`, then `azd provision`.

```python
# pip install msal
import os
import msal

app = msal.ConfidentialClientApplication(
    client_id=os.environ["WORKLOAD_CLIENT_ID"],
    authority=f"https://login.microsoftonline.com/{os.environ['TENANT_ID']}",
    # Prefer a certificate: {"private_key": open("workload.pem").read(), "thumbprint": "<thumbprint>"}
    client_credential=os.environ["WORKLOAD_CLIENT_SECRET"],  # injected from Key Vault, never hard-coded
)
result = app.acquire_token_for_client(scopes=[f"api://{os.environ['API_CLIENT_ID']}/.default"])
if "access_token" not in result:
    raise RuntimeError(result.get("error_description"))
token = result["access_token"]  # contains roles: ["ContentFlow.Operator"]; MSAL caches it until expiry
```

#### Workload with a managed identity

Assign the app role to the managed identity's service principal, as in step 2 with its object ID, and add its
**client ID** to `AUTH_ALLOWED_CLIENT_APP_IDS`. Then:

```python
from azure.identity import ManagedIdentityCredential

credential = ManagedIdentityCredential(client_id="<managed-identity-client-id>")
token = credential.get_token(f"api://{API_CLIENT_ID}/.default").token
```

#### Delegated token for a script (device code)

Register a public client for interactive tools, grant it the delegated scope, and approve it:

```bash
CLI_APP_ID=$(az ad app create --display-name "contentflow-cli-<env-name>" \
  --is-fallback-public-client true --query appId -o tsv)
az ad sp create --id "$CLI_APP_ID"
# 191b280e-1fa6-48f1-a15d-c0f79b9ccbef is the user_impersonation scope ID created by the azd hook
az ad app permission add --id "$CLI_APP_ID" --api "$API_CLIENT_ID" \
  --api-permissions 191b280e-1fa6-48f1-a15d-c0f79b9ccbef=Scope
az ad app permission admin-consent --id "$CLI_APP_ID"      # requires an administrator
azd env set AUTH_ALLOWED_CLIENT_APP_IDS "$CLI_APP_ID"      # comma-separate multiple client IDs
azd provision
```

The signed-in user still needs a ContentFlow app role.

```python
import msal

app = msal.PublicClientApplication(CLI_APP_ID, authority=f"https://login.microsoftonline.com/{TENANT_ID}")
flow = app.initiate_device_flow(scopes=[f"api://{API_CLIENT_ID}/user_impersonation"])
print(flow["message"])                       # open the URL and enter the code
result = app.acquire_token_by_device_flow(flow)
token = result["access_token"]               # scp: user_impersonation, roles: the user's app roles
```

### Create → approve → execute → poll → fetch the result (curl)

Separation of duties needs two identities: an **Author** saves the pipeline and an **Approver** approves it.
`$AUTHOR_TOKEN`, `$APPROVER_TOKEN` and `$OPERATOR_TOKEN` hold tokens from the flows above. A single Admin token
can't approve its own revision unless `PIPELINE_ALLOW_SELF_APPROVAL=true`.

1. Upload an input document through the API (Operator). The returned item, without `size`, is the content item for step 4.

   ```bash
   ITEM=$(curl -sS -X POST "$API/content/uploads" -H "Authorization: Bearer $OPERATOR_TOKEN" \
     -F "files=@./invoice-001.pdf" | jq -c '.items[0] | del(.size)')
   ```

   Alternatively, write the blob with Azure Storage RBAC (Storage Blob Data Contributor and network access to the
   account) and reference it as `{"id": {"container": "content", "path": "inbox/invoice-001.pdf"}}`:

   ```bash
   az storage blob upload --auth-mode login --account-name "$STORAGE_ACCOUNT" \
     --container-name content --name inbox/invoice-001.pdf --file ./invoice-001.pdf
   ```

2. Create the pipeline (Author). The containers run as a non-root user, so the example writes temporary files under `/tmp`.

   ```bash
   cat > pipeline.yaml <<'EOF'
   pipeline:
     name: invoice-extraction
     description: Extract text from invoice PDFs supplied by the caller
     executors:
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
           path_template: "results/${inputs.document_type}/${execution.id}/"
     execution_sequence: [retrieve, extract, save]
   EOF

   PIPELINE=$(jq -n --rawfile yaml pipeline.yaml \
     '{name: "invoice-extraction", description: "Invoice text extraction", yaml: $yaml, tags: ["invoices"]}' |
     curl -sS -X POST "$API/pipelines/" -H "Authorization: Bearer $AUTHOR_TOKEN" \
       -H "Content-Type: application/json" -d @-)
   PIPELINE_ID=$(echo "$PIPELINE" | jq -r .id)
   REVISION=$(echo "$PIPELINE" | jq -r .revision)
   ```

3. Approve the current revision (Approver, a different identity).

   ```bash
   curl -sS -X POST "$API/pipelines/$PIPELINE_ID/approve" \
     -H "Authorization: Bearer $APPROVER_TOKEN" -H "Content-Type: application/json" \
     -d "{\"revision\": $REVISION}" | jq '{approval_status, approved_revision, approved_by}'
   ```

4. Execute (Operator). The call is safe to retry with the same `Idempotency-Key`.

   ```bash
   ACCEPTED=$(curl -sS -X POST "$API/pipelines/$PIPELINE_ID/execute" \
     -H "Authorization: Bearer $OPERATOR_TOKEN" -H "Content-Type: application/json" \
     -H "Idempotency-Key: invoice-001" \
     -d "{\"inputs\": {\"content\": [$ITEM], \"parameters\": {\"document_type\": \"invoice\"}}}")
   EXECUTION_ID=$(echo "$ACCEPTED" | jq -r .execution_id)
   ```

5. Poll until the execution is terminal.

   ```bash
   while :; do
     STATUS=$(curl -sS "$API/pipelines/executions/$EXECUTION_ID" -H "Authorization: Bearer $OPERATOR_TOKEN")
     STATE=$(echo "$STATUS" | jq -r .status)
     [[ "$STATE" =~ ^(completed|failed|cancelled)$ ]] && break
     sleep 5   # honour Retry-After
   done
   echo "$STATUS" | jq '{status, error, outputs: .outputs.content_count, artifact: .result_artifact.blob_path}'
   ```

6. Fetch the result, either inline or as the immutable artifact through the API.

   ```bash
   echo "$STATUS" | jq '.outputs.content'
   curl -sS "$API/pipelines/executions/$EXECUTION_ID/result" -H "Authorization: Bearer $OPERATOR_TOKEN" -o result.json
   sha256sum result.json   # compare with .result_artifact.sha256
   ```

Optionally, stream the events while the execution runs:

```bash
curl -N -sS "$API/pipelines/executions/$EXECUTION_ID/stream" -H "Authorization: Bearer $OPERATOR_TOKEN"
```

### The same flow in Python (httpx)

```python
# pip install httpx msal
import contextlib
import hashlib
import os
import time
import httpx

API = "https://<api-host>/api"
TERMINAL = {"completed", "failed", "cancelled"}


def client(token: str) -> httpx.Client:
    return httpx.Client(base_url=API, headers={"Authorization": f"Bearer {token}"}, timeout=30)


def save_and_approve(author_token: str, approver_token: str, yaml_text: str) -> str:
    with client(author_token) as c:
        r = c.post("/pipelines/", json={"name": "invoice-extraction", "yaml": yaml_text})
        r.raise_for_status()
        pipeline = r.json()
    with client(approver_token) as c:
        c.post(f"/pipelines/{pipeline['id']}/approve", json={"revision": pipeline["revision"]}).raise_for_status()
    return pipeline["id"]


def upload(operator_token: str, *paths: str) -> list[dict]:
    """Upload local files; returns content items for inputs.content."""
    with contextlib.ExitStack() as stack, client(operator_token) as c:
        files = [("files", (os.path.basename(path), stack.enter_context(open(path, "rb")))) for path in paths]
        r = c.post("/content/uploads", files=files, timeout=300)
        r.raise_for_status()  # 201
    return [{"id": item["id"]} for item in r.json()["items"]]


def run(operator_token: str, pipeline_id: str, content: list[dict], key: str) -> dict:
    body = {"inputs": {"content": content, "parameters": {"document_type": "invoice"}}}
    with client(operator_token) as c:
        accepted = c.post(f"/pipelines/{pipeline_id}/execute", json=body, headers={"Idempotency-Key": key})
        if accepted.status_code == 429:
            raise RuntimeError(f"Rate limited; retry after {accepted.headers.get('Retry-After')} s")
        accepted.raise_for_status()  # 202
        status_path = accepted.headers["Location"].removeprefix("/api")
        delay = int(accepted.headers.get("Retry-After", "5"))
        while True:
            time.sleep(delay)
            r = c.get(status_path)
            r.raise_for_status()
            execution = r.json()
            if execution["status"] in TERMINAL:
                return execution
            delay = int(r.headers.get("Retry-After", delay))


def download_result(operator_token: str, execution: dict) -> bytes:
    with client(operator_token) as c:
        r = c.get(f"/pipelines/executions/{execution['id']}/result")
        r.raise_for_status()
    if hashlib.sha256(r.content).hexdigest() != execution["result_artifact"]["sha256"]:
        raise ValueError("Result artifact integrity check failed")
    return r.content
```

## Related documents

- [Security model](04-security.md): identity layers, roles, EasyAuth, network and secret handling
- [Pipeline authoring](06-pipeline-authoring.md): the YAML model referenced by `yaml`
- [Worker and vaults](10-worker-and-vaults.md): continuous processing through vaults
- [Operations](11-operations.md): monitoring, audit events and runbooks
- [Configuration reference](12-configuration-reference.md): every API setting mentioned here
- [Local development](13-local-development.md): running the API locally and its tests
