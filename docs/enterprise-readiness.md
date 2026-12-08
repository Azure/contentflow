# Enterprise Readiness

This document maps the findings of the ContentFlow architecture review (findings F-01 to F-16 and the
"Evidence Required for Production Decision" list) to the controls implemented in this repository, and
describes how to operate them. It covers the shared ContentFlow codebase; client-specific executors
named in the review (API fetch/callback, registro validation, field extractor) are not part of this
repository.

## Summary

| Area | Control |
|---|---|
| Identity | Microsoft Entra ID on every API call (signature, issuer, tenant, audience, expiry, scope or app role) and an approved-caller allowlist; Container Apps authentication in front of the API (401 without a valid token from an approved client) and the web app (sign-in before the app is served); MSAL sign-in and route guard in the web app |
| Authorization | App roles `ContentFlow.Reader`, `Operator`, `Author`, `Approver`, `Admin`; operators only see their own executions |
| Execution correctness | Request inputs (content items and declared `${inputs.<name>}` parameters) reach the workflow; outputs can be scoped with `${execution.id}` |
| Durability | Cosmos DB job records with lease-fenced ownership, attempts, cross-replica cancellation, graceful drain and recovery of expired leases |
| Async contract | `202 Accepted` + `Location` + `Retry-After`; terminal result and an immutable result artifact on the status resource; `Idempotency-Key` |
| Secrets | `${keyvault:<name>}` references resolved with managed identity; literal credentials rejected on save and redacted on read; log redaction |
| Governance | Pipeline revisions, approval with author/approver separation, executions run the approved snapshot; audit events |
| Host hardening | Explicit CORS allowlist (app and ingress), no docs in production, generic errors, body-size and rate limits, security headers, non-root containers |
| Least privilege | Workload identity limited to data-plane roles; dedicated pull-only identity for the web app; internal-only worker |
| Network | `private` mode: private endpoints with public network access disabled, internal Container Apps environment, hub-and-spoke with a created or reused landing zone hub; optional zone redundancy in both modes |
| Operations | Probes, termination grace period, retention (Cosmos TTL, blob lifecycle), alert rules, CI with tests, dependency audit and CodeQL |

## Findings

| Finding | Status | Implementation | Verification |
|---|---|---|---|
| **F-01** Execution ignores request inputs | Fixed | `contentflow-api/app/services/pipeline_definition.py` validates `inputs.content` / `inputs.parameters`; `execution_runner.py` passes content to `execute_stream` and fills `${inputs.*}` / `${execution.*}` | `test_execution_runner.py::test_concurrent_runs_with_different_inputs_are_distinct_and_attributed`, `::test_real_contentflow_workflow_receives_request_content`; live: two concurrent runs produced distinct, correctly attributed, execution-scoped outputs |
| **F-02** No authentication or authorization | Fixed | `app/core/auth.py` (Entra token validation, roles, allowlist), role dependencies on every router, placeholder user removed, caller recorded on pipelines and executions; Entra app registrations created by `infra/scripts/entra_app_registrations.py`; Container Apps authentication (`ENABLE_CONTAINER_APPS_AUTH`) as a second, platform-level check | `test_security.py` (anonymous 401 on every `/api` route, invalid tokens, roles); live: anonymous sweep of 22 routes returned 401, foreign-audience token rejected, app-only workload tokens and role checks verified |
| **F-03** Frontend pseudo-authentication | Fixed | localStorage token path and its README procedure removed; MSAL (`src/lib/auth/msal.ts`), `AuthGate`, authenticated fetch-based event stream | live: unauthenticated users see the sign-in gate; sign-in uses authorization code with PKCE for the API scope |
| **F-04** Wildcard CORS with credentials | Fixed at all layers | App: allowlist, `*` dropped, no credentials (`app/settings.py`, `main.py`); SSE handler no longer sets CORS headers; ingress: `corsAllowedOrigins` in `container-app.bicep`; App Configuration | `test_security.py::test_cors_*`; live: untrusted origin receives no `Access-Control-Allow-Origin` at the ingress, the web origin does (without credentials) |
| **F-05** Credentials in pipeline definitions | Fixed (mechanism) | Secret settings must be `${keyvault:...}` or `${ENV}` (400 otherwise); literal values redacted in `yaml`, `approved_yaml` and `nodes` on read | `test_pipelines_api.py::test_literal_credentials_*`, `::test_legacy_literal_credentials_are_redacted_on_read`. **Action for existing deployments:** export pipelines and rotate any credential stored as a literal value |
| **F-06** Accepted work not durable | Fixed | `pipeline_execution_service.py` (patch operations with ownership predicates), `execution_runner.py` (claim, heartbeat lease, cancel flag, drain and release, expired-lease recovery, max attempts, legacy orphan reconciliation); no temp YAML files; API keeps ≥1 replica with a 300 s termination grace period | `test_execution_runner.py`; live: execution survived a revision restart (drained), and with a 5 s drain window was released by the old replica and completed by a new one; running execution cancelled from the API |
| **F-07** Reduce to the required surface | Implemented as options | `DEPLOYMENT_PROFILE=api-only` (no worker, web or vaults), `PIPELINE_AUTHORING_ENABLED`, `EXECUTION_ALLOWED_PIPELINES`; editor retained behind Entra roles, approval and audit; worker internal-only; least-privilege identities | `test_pipelines_api.py::test_execution_allowlist_*`, `::test_authoring_can_be_disabled`; live role assignment listing |
| **F-08** Secrets out of pipeline definitions | Fixed | Key Vault (`infra/bicep/modules/key-vault.bicep`), `contentflow-lib/contentflow/utils/secrets.py`, `BaseExecutor` resolves `${keyvault:<name>[/<version>]}` and fails closed | `contentflow-lib/tests/test_secrets.py`; live: pipeline using `${keyvault:...}` completed; a missing secret failed the execution with no fallback |
| **F-09** Private integration boundary | Implemented | `private` deployment mode: workload VNet (created or existing), internal Container Apps environment with its own private DNS zone, private endpoints for Storage, Cosmos DB, App Configuration, Key Vault, Container Registry and AI Foundry with public network access disabled (the registry keeps an Entra-only public endpoint for azd remote builds unless `ACR_PUBLIC_NETWORK_ACCESS=Disabled`), and a created hub (Bastion, Windows jumpbox) or a reused Azure Landing Zone hub (peering, central private DNS zones, optional firewall egress) | See [Private mode verification](#private-mode-verification) |
| **F-10** Private-mode infrastructure defects | Fixed | The `ailz-integrated` mode was replaced by `private` mode: one private-endpoint module with a single DNS zone group per endpoint (the previous per-service workaround could add a second zone group), deployment settings passed to the apps as environment variables (App Configuration keys, which override them, are written in basic mode; a private store can only be written from inside the network or through an Azure Resource Manager private link), input validation in the `preprovision` hook; Log Analytics/Application Insights are now created in both modes when not supplied, and workspace keys are resolved consistently | `az bicep build` (former BCP318 warning removed); `azd provision --preview` |
| **F-11** Completion and replay contract | Fixed (generic) | Result artifact at `executions/<execution_id>/result.json` written with overwrite disabled; URL, ETag, version ID and SHA-256 persisted atomically with the terminal status; replays adopt the committed artifact; `Idempotency-Key`; blob output records URL, ETag and version ID | `test_execution_runner.py::test_result_artifact_is_written_once_and_never_overwritten`; live: overwrite of a committed artifact refused, idempotent replay and conflict verified |
| **F-12** Data and logging controls | Partially (generic) | Log redaction of tokens, keys, SAS signatures and SSN-like values; execution retention (Cosmos TTL) and artifact lifecycle (`EXECUTION_RETENTION_DAYS`); operators restricted to their own executions; event payloads bounded | `test_secrets.py`; live TTL and lifecycle settings. Data classification and access reviews remain organisational tasks |
| **F-13** AI governance | Directional | Model deployment is configurable per environment; deterministic validation remains the recommended authority. Evaluation sets and thresholds are workload-specific | — |
| **F-14** Availability and information disclosure | Fixed | Docs disabled outside development, global handler with correlation id, validation errors never echo input, no `str(e)` leaks, body-size limit, per-caller and failed-authentication rate limits, security headers | `test_security.py`; live: docs 404, security headers present |
| **F-15** Async execution contract | Fixed | `202 Accepted`, `Location`, `Retry-After`; status resource returns `outputs` and `result_artifact` when terminal | `test_pipelines_api.py::test_execute_returns_202_*`; live |
| **F-16** Delivery and operating baseline | Implemented | `.github/workflows/ci.yml` (tests, pip-audit, npm audit, Bicep build, dependency review), `codeql.yml`; liveness/readiness/startup probes; alert rules; non-root images; re-provisioning keeps deployed images | CI definitions; live alert rules and probes |
| Availability configuration | Option | `ENABLE_ZONE_REDUNDANCY=true` makes the Container Apps environment (VNet-integrated in both modes), Cosmos DB, Storage (ZRS) and the registry zone-redundant and runs at least `ZONE_REDUNDANT_MIN_REPLICAS` replicas per app | Must be chosen before the first deployment; confirm against the workload's availability requirement |

## Private mode verification

Verified on a new `private` deployment (westus3, created hub with Bastion and a Windows jumpbox, zone redundancy on;
Cosmos DB single-zone because zone-redundant Cosmos DB capacity was not available to the subscription in the region):

| Layer | Check | Result |
|---|---|---|
| From the internet | Storage blob/queue, Key Vault (`ForbiddenByConnection`), Cosmos DB (firewall), App Configuration, AI Foundry (`Public access is disabled`) and registry data-plane requests from a public IP | All refused |
| From the internet | `api-*` and `web-*` host names of the internal environment | Not resolvable |
| From the hub (jumpbox, over peering) | All 9 private endpoint host names and the environment domain | Resolve to private IPs (workload VNet) |
| From the hub | API `/healthz`, `/readyz` 200; anonymous `/api/*` 401; web sign-in redirect; Entra reachable through the NAT gateway | Pass |
| Inside the workload network (Container Apps job, 21 checks) | Private DNS for every dependency; EasyAuth (401 anonymous, app-only token accepted); CORS preflight; blob upload through the storage endpoint; pipeline saved and approved (Cosmos DB); execution retrieve → PDF extract → Azure OpenAI summary → blob output, with the summary generated through the AI Foundry endpoint; result artifact; Key Vault reference fails closed | 21/21 |
| Key Vault audit log | `SecretGet` for the missing secret | 404 from Container Apps subnet IPs (10.20.0.x/10.20.1.x) |
| Deployment flow | `azd up` from outside the network: images built by ACR quick tasks (pushed over the registry's Entra-only public endpoint), apps pull through the private endpoint, `postdeploy` hook applies replicas and probes | Pass |

Container Apps authentication on the existing basic deployment: anonymous API requests (22 routes), malformed and
foreign-audience tokens get 401 at the platform; CORS preflight and probes unaffected; the web app serves no content or
runtime configuration before sign-in and signs users in with the ID token flow (no client secret).

## Execution contract

```http
POST /api/pipelines/{pipeline_id}/execute
Authorization: Bearer <token for api://<api-client-id>>
Idempotency-Key: <optional caller key>

{
  "inputs": {
    "content": [{"id": {"source_type": "azure_blob", "container": "content", "path": "inbox/doc.pdf"}}],
    "parameters": {"label": "case-42"}
  }
}
```

The response is `202 Accepted` with `Location: /api/pipelines/executions/{execution_id}` and
`Retry-After`. Poll the status resource until `status` is `completed`, `failed` or `cancelled`. A
completed record contains `outputs` (inline when small) and `result_artifact` (blob URL, ETag, version
ID, SHA-256). Parameters are declared by referencing `${inputs.<name>}` in the pipeline definition;
undeclared or missing parameters are rejected, and only allowlisted source types and containers are
accepted for content items.

## Operations

**Roles.** Assign app roles in Entra ID (Enterprise applications > `contentflow-api-<env>`). Calling
workloads need an app role and their client ID in `AUTH_ALLOWED_CLIENT_APP_IDS`
(see [infra/README.md](../infra/README.md#authentication-authorization-and-enterprise-controls)).

**Approving pipelines.** Every definition change creates a new draft revision. An Approver (not the
author, unless `PIPELINE_ALLOW_SELF_APPROVAL=true`) approves the current revision in the builder or
with `POST /api/pipelines/{id}/approve {"revision": n}`. Executions keep running the previously approved
revision until then. Pipelines created before this change start as drafts and must be approved once.

**Secrets.** Store credentials in the provisioned Key Vault and reference them as
`${keyvault:<name>}`. To rotate, add a new secret version; values are cached for at most five minutes.

**Stuck or interrupted executions.** No manual action is normally required: a replica that stops
releases its executions, and executions whose replica disappeared are recovered when their 60 s lease
expires (up to `EXECUTION_MAX_ATTEMPTS`, then failed). Check ownership history in the execution's
`execution_started` / `execution_released` / `execution_recovered` events. Cancel with
`POST /api/pipelines/executions/{id}/cancel`.

**Rollback.** Container Apps run a single active revision; redeploy the previous image
(`azd deploy` from the previous commit) or activate the previous revision. Execution records and
leases are compatible across revisions.

**Audit and alerts.** Security-relevant actions are logged as audit events:

```kusto
AppTraces
| where isnotempty(Properties.audit_action)
| project TimeGenerated, Action = tostring(Properties.audit_action), Outcome = tostring(Properties.audit_outcome),
          Resource = tostring(Properties.audit_resource_id), Caller = tostring(Properties.audit_caller_object_id)
| order by TimeGenerated desc
```

Alert rules fire on failed or abandoned executions, recovered executions, API server errors and spikes
in authentication failures; set `ALERT_EMAIL` to receive notifications.

## Remaining decisions and follow-ups

- Availability: decide whether zone redundancy and multi-region are required.
- Private connectivity with an existing landing zone hub: validate DNS resolution and firewall egress from the
  consuming network for each landing zone.
- AI governance (F-13): maintain evaluation sets, thresholds and prompt/model versioning per workload.
