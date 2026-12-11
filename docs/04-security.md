# Security and enterprise readiness

This document describes ContentFlow's security model — identity, authorization, governance, secrets, network, data
protection, host hardening, audit and supply chain — and maps it to the findings of the ContentFlow architecture
review (F-01 to F-16). It ends with the known limitations to plan for and a checklist for production. Use it in
security reviews with customers.

## Contents

- [Security model at a glance](#security-model-at-a-glance)
- [Authentication](#authentication)
- [Roles and permissions](#roles-and-permissions)
- [Pipeline governance](#pipeline-governance)
- [Governance across hosts and configuration](#governance-across-hosts-and-configuration)
- [Secrets](#secrets)
- [Managed identities and RBAC](#managed-identities-and-rbac)
- [Network security](#network-security)
- [Data protection](#data-protection)
- [Host and API hardening](#host-and-api-hardening)
- [Audit and security monitoring](#audit-and-security-monitoring)
- [Supply chain and delivery](#supply-chain-and-delivery)
- [Enterprise readiness mapping (F-01 to F-16)](#enterprise-readiness-mapping-f-01-to-f-16)
- [Private mode verification](#private-mode-verification)
- [Known limitations](#known-limitations)
- [Production security checklist](#production-security-checklist)

## Security model at a glance

```mermaid
flowchart LR
    caller(["User or workload"]) -->|"1. Entra token"| ea["Container Apps authentication<br/>issuer, audience, approved client"]
    ea -->|"2."| app["API: token validation<br/>tenant, scope or role, allowlist"]
    app -->|"3."| rbac["App roles per endpoint<br/>Reader · Operator · Author · Approver · Admin"]
    rbac -->|"4."| gov["Governance<br/>approved revision only,<br/>separation of duties"]
    gov -->|"5."| run["Execution with managed identity<br/>data-plane RBAC, Key Vault references"]
    run -->|"6."| net["Private endpoints (private mode)<br/>public access disabled"]
    app -.-> audit[("Audit events<br/>Application Insights")]
```

| Area | Control |
|---|---|
| Identity | Microsoft Entra ID on every API call (signature, issuer, tenant, audience, expiry, scope or app role) and an approved-caller allowlist; Container Apps authentication in front of the API (401 without a valid token from an approved client) and the web app (sign-in before anything is served); MSAL sign-in and route guard in the web app |
| Authorization | App roles `ContentFlow.Reader`, `Operator`, `Author`, `Approver`, `Admin`; operators only see their own executions |
| Execution correctness | Request inputs (content items and declared `${inputs.<name>}` parameters) reach the workflow; outputs can be scoped with `${execution.id}` |
| Durability | Cosmos DB job records with lease-fenced ownership, attempts, cross-replica cancellation, graceful drain and recovery of expired leases |
| Async contract | `202 Accepted` + `Location` + `Retry-After`; terminal result and an immutable result artifact; `Idempotency-Key` |
| Secrets | `${keyvault:<name>}` references resolved with managed identity; literal credentials rejected on save and redacted on read; log redaction |
| Governance | Pipeline revisions, approval with author/approver separation, API executions run the approved snapshot; audit events |
| Host hardening | Explicit CORS allowlist (app and ingress), no interactive docs in production, generic errors, body-size and rate limits, security headers, non-root API and worker containers |
| Least privilege | Workload identity limited to data-plane roles; pull-only identity for the web app; internal-only worker |
| Network | `private` mode: private endpoints with public network access disabled, internal Container Apps environment, hub-and-spoke with a created or reused landing-zone hub; optional zone redundancy |
| Operations | Probes, termination grace period, retention (Cosmos DB TTL, blob lifecycle), alert rules, CI with tests, dependency audits and CodeQL |

## Authentication

### Token validation in the API

[`contentflow-api/app/core/auth.py`](../contentflow-api/app/core/auth.py) validates every request to `/api/*`:

| Check | Rule |
|---|---|
| Signature | RS256 against the tenant's signing keys (`https://login.microsoftonline.com/<tenant>/discovery/v2.0/keys`), cached for an hour and refreshed on unknown key IDs |
| Issuer | `https://login.microsoftonline.com/<tenant>/v2.0` or `https://sts.windows.net/<tenant>/` |
| Tenant | `tid` must equal `AUTH_TENANT_ID` |
| Audience | `api://<api-client-id>` or `<api-client-id>` |
| Lifetime | `exp` and `iat` required; 60 s clock skew |
| Required claims | `exp`, `iat`, `iss`, `aud`, `tid`, `oid` |
| Calling application | `azp`/`appid` must be in `AUTH_ALLOWED_CLIENT_APP_IDS` (the web app plus any approved workloads) |
| Delegated (user) tokens | Must carry the `user_impersonation` scope; roles come from the user's app role assignments |
| Application tokens | Must carry at least one ContentFlow app role |

Failures return a generic `401`/`403`, increment a per-IP failure limiter and emit an `authentication.failed` or
`authorization.denied` audit event. Anonymous endpoints are limited to `/`, `/healthz` and `/readyz`.

`AUTH_ENABLED=false` is accepted only when `ENVIRONMENT` is a development value (`development`, `dev`, `local`,
`test`); the API refuses to start otherwise. In development mode every request acts as a local `ContentFlow.Admin`.

### Container Apps authentication (EasyAuth)

With `ENABLE_CONTAINER_APPS_AUTH=true` (default) the platform checks requests before they reach the containers:

| App | Unauthenticated action | Validation |
|---|---|---|
| API | `Return401` (excluded: `/`, `/healthz`, `/readyz`) | Entra issuer (v2), audiences `api://<api-client-id>` and `<api-client-id>`, allowed client applications = the approved callers |
| Web | `RedirectToLoginPage` | Entra sign-in with the web app registration (ID token, `form_post`, no client secret); token store disabled |

This is defense in depth: malformed, expired and foreign-audience tokens are rejected at the edge, and the web app's
static files and runtime configuration are not served to anonymous users. CORS preflight requests are answered by
the ingress before authentication.

### Web app sign-in

The SPA uses MSAL (`@azure/msal-react`) with authorization code + PKCE to obtain a delegated token for
`api://<api-client-id>/user_impersonation`. The web app registration is pre-authorized for that scope, so users
aren't prompted for consent. The token is attached to every API call, including the execution event stream
(fetch-based, so the token travels in a header rather than a URL). No tokens are stored in `localStorage` by
application code.

## Roles and permissions

App roles are defined on `contentflow-api-<env>`; the API's service principal requires assignment, so only assigned
users, groups and workloads can obtain tokens for it.

| Role | Grants |
|---|---|
| `ContentFlow.Reader` | Read pipelines (credentials redacted), the executor catalog, vaults and **all** executions; detailed health |
| `ContentFlow.Operator` | Execute approved pipelines; read, stream and cancel **own** executions |
| `ContentFlow.Author` | Create and update pipelines and vaults |
| `ContentFlow.Approver` | Approve the current revision of a pipeline (not one they authored) |
| `ContentFlow.Admin` | Everything, including deletes; implicitly holds every role |

Roles combine (a user can be Author and Operator). The full endpoint-by-role matrix is in the
[API reference](09-api-reference.md#role-matrix). The API enforces every rule; the UI only disables **Save** and
**Execute** and hides **Approve** for users without the role, and shows an error notification for other actions
([Web UI guide — roles](05-web-ui-guide.md#what-each-role-can-do)).

Typical assignments:

| Persona | Roles |
|---|---|
| Business user who runs approved pipelines | Operator |
| Pipeline developer | Author, Operator (and Reader to see others' executions) |
| Change approver | Approver, Reader |
| Calling workload | Operator (app role on its managed identity or service principal) |
| Platform operator | Reader (Admin only for break-glass) |

## Pipeline governance

| Control | Behaviour | Setting |
|---|---|---|
| Revisions | Every save of a changed definition creates a new revision (draft) and records the author | — |
| Approval | Only an approved revision can be executed; the execution stores the approved YAML snapshot | `PIPELINE_APPROVAL_REQUIRED` (`true`) |
| Separation of duties | The author of a revision can't approve it | `PIPELINE_ALLOW_SELF_APPROVAL` (`false`) |
| Executions keep running the approved revision | Editing a pipeline doesn't affect executions until the new revision is approved | — |
| Authoring switch | Create/update/approve/delete disabled through the API (execute-only service) | `PIPELINE_AUTHORING_ENABLED` (`true`) |
| Execution allowlist | Only listed pipeline IDs can be executed | `EXECUTION_ALLOWED_PIPELINES` |
| Input allowlist | Content items must be `azure_blob` items in allowlisted containers; paths are normalised and traversal rejected; parameters must be declared by the pipeline and can't inject secret references | `EXECUTION_ALLOWED_CONTENT_SOURCE_TYPES`, `EXECUTION_ALLOWED_CONTAINERS`, `EXECUTION_MAX_CONTENT_ITEMS` (100) |
| Deployment profile | `api-only` removes the web app, worker and vault routes | `DEPLOYMENT_PROFILE` |

Pipelines created before approval existed start as drafts and must be approved once.

## Governance across hosts and configuration

The same governance rules apply to API executions and to continuous vault processing, and security-relevant
configuration can't be changed through App Configuration:

| Control | Behaviour |
|---|---|
| Vault processing runs the approved revision | The worker applies the API's rule: with `PIPELINE_APPROVAL_REQUIRED` it runs `approved_yaml`. Disabled pipelines, pipelines without an approved revision and pipelines that need `${inputs.*}` parameters are **skipped**, with one `skipped` record per vault and condition. A saved change takes effect only after approval. |
| Sub-pipelines that reference saved pipelines | The referenced pipeline must be enabled and (with approval required) approved, and can't take parameters. The API resolves the revision when the execution is requested and freezes it on the execution record, so a recovered execution runs exactly the same definitions. |
| Environment-only security settings | `ENVIRONMENT`, `DEBUG`, `AUTH_*`, `CORS_*`, `PIPELINE_*`, `FEATURE_*`, `EXECUTION_*`, `RATE_LIMIT_*`, `UPLOAD_*` and similar are read only from the container environment; App Configuration values for them are ignored and logged ([details](12-configuration-reference.md#environment-only-api-settings)). Changing them needs Azure RBAC on the container app. |
| Execution history | `GET /api/pipelines/{id}/executions` returns the same public view as the single-execution endpoint (no `pipeline_snapshot`, `request_sha256` or frozen sub-pipeline YAML) |
| Storage boundary | Blob content items always target this deployment's storage account; a different `source_name` is rejected. Vault uploads only go to a vault source in this deployment's account. |
| Uploads | Execution uploads (Operator) go to `uploads/<caller-object-id>/<uuid>/`; vault uploads (Author or Operator) go to the vault's source path and are processed by its approved pipeline. Uploads never overwrite, are bounded by `UPLOAD_MAX_FILE_BYTES` and `UPLOAD_MAX_FILES`, and emit `content.uploaded` / `vault.content_uploaded` audit events. |

Treat **vault upload** as a way to start processing: anyone with Author or Operator can feed documents to a vault's
approved pipeline.

## Secrets

- **References, not values.** Executor settings whose names look like credentials (`api_key`, `*_account_key`,
  `access_key`, `subscription_key`, `client_secret`, `password`, `sas_token`, `token`, `connection_string`, …) must be
  `${keyvault:<secret-name>[/<version>]}` or `${ENV_VAR}`. The API rejects literal values with `400` and redacts
  legacy literal values on read (`yaml`, `approved_yaml`, `nodes`).
- **Resolution.** [`contentflow-lib/contentflow/utils/secrets.py`](../contentflow-lib/contentflow/utils/secrets.py)
  resolves Key Vault references at run time with the workload identity against `AZURE_KEY_VAULT_URL`, caches values
  for at most 5 minutes and **fails closed**: a missing secret fails the execution; there is no fallback to literals.
- **Rotation.** Add a new secret version; running replicas pick it up within the cache window. Pin a version with
  `${keyvault:name/<version>}` when needed.
- **Prefer managed identity.** Most executors support `default_azure_credential` for Azure services, which needs no
  secret at all.
- **Redaction.** Logs and stored events are scrubbed of JWTs, bearer tokens, SAS signatures, account keys, passwords
  and SSN-like values.
- **Infrastructure.** No connection strings or keys are used between components; Cosmos DB and Storage have local
  authentication disabled; AI Foundry disables local auth; the registry admin user is disabled.

Adding a secret: `az keyvault secret set --vault-name <kv-name> --name <name> --value <value>` (from inside the network in
private mode). The deployer receives *Key Vault Secrets Officer*; the workload identity only *Key Vault Secrets User*.

## Managed identities and RBAC

| Principal | Scope | Role |
|---|---|---|
| Workload identity `id-<token>` (API, worker) | Storage account | Storage Blob Data Contributor, Storage Queue Data Contributor |
| | Cosmos DB | Cosmos DB SQL data contributor (custom data-plane role) |
| | App Configuration | App Configuration Data Reader |
| | Key Vault | Key Vault Secrets User |
| | AI Foundry account | Azure AI User (shown as *Foundry User* in the portal) |
| | Container Registry | AcrPull |
| Web identity `id-web-<token>` | Container Registry | AcrPull |
| Deploying user | Storage | Blob and Queue Data Contributor (setup, uploads) |
| | Cosmos DB | Data contributor |
| | App Configuration | App Configuration Data Owner |
| | Key Vault | Key Vault Secrets Officer |

The workload identity has **no** management-plane roles. Executors that call other services (AI Search, Document
Intelligence, external storage) need the corresponding data-plane role granted to `id-<token>` on those resources —
see each executor's prerequisites in the [Executor reference](07-executor-reference.md).

## Network security

| Aspect | Basic mode | Private mode |
|---|---|---|
| API ingress | External, HTTPS only; EasyAuth; CORS allowlist | Internal environment (VNet only) |
| Web ingress | External, HTTPS only; EasyAuth sign-in | Internal environment |
| Worker ingress | Internal only (health API) | Internal only |
| PaaS data planes | Public endpoints, Entra-only | Private endpoints; public network access disabled |
| Container Registry | Public, Entra-only | Private endpoint for pulls; Entra-only public endpoint for azd remote builds (or fully private with `ACR_PUBLIC_NETWORK_ACCESS=Disabled`) |
| Egress | Platform-managed | Platform-managed, or forced through the hub firewall (`HUB_FIREWALL_PRIVATE_IP`) |
| Administrative access | Portal/CLI | Bastion + jumpbox, or VPN/ExpressRoute through the hub |

CORS is an explicit allowlist (the web origin plus `API_ADDITIONAL_CORS_ORIGINS`), with no credentials and no
wildcards, enforced at both the Container Apps ingress and the application. Topology details:
[Architecture — Network topologies](02-architecture.md#network-topologies) and
[Deployment guide — Private mode](03-deployment-guide.md#private-mode).

## Data protection

| Topic | Implementation | Customer decision |
|---|---|---|
| Encryption at rest | Platform-managed keys on Storage, Cosmos DB, Key Vault, AI Foundry | Customer-managed keys aren't configured by the template; add them if required |
| Encryption in transit | TLS on all endpoints; `allowInsecure` disabled on ingress | — |
| Data residency | Resources in `AZURE_LOCATION`; AI in `AZURE_AI_FOUNDRY_LOCATION` | `GlobalStandard` model deployments may process prompts in any Azure region. For residency requirements use `DataZoneStandard` or `Standard` (`AI_MODEL_SKU_NAME`, `AI_CU_*_SKU_NAME`) where available |
| Retention | Execution and vault execution records: Cosmos DB TTL; result artifacts: blob lifecycle rule (`EXECUTION_RETENTION_DAYS`, 90); blob soft delete 7 days | Set retention to policy; pipeline outputs and source documents follow your own policies |
| Isolation of results | Operators see only their own executions; outputs can be scoped per execution with `${execution.id}` | Use separate containers or accounts per business unit if required |
| Backup | Cosmos DB continuous backup (7 days); blob soft delete | Define RPO/RTO; multi-region isn't configured |
| Logging of content | Executor logs and events are size-bounded and redacted; document content isn't logged by default | Avoid `debug_mode` on production pipelines that handle sensitive data |

## Host and API hardening

| Control | Implementation |
|---|---|
| Interactive docs | `/docs`, `/redoc`, `/openapi.json` disabled outside development (`API_DOCS_ENABLED`) |
| Errors | Global handler returns generic messages with a correlation id; validation errors don't echo input; no exception text in responses |
| Request size | `MAX_REQUEST_BODY_BYTES` (2 MiB) |
| Rate limits | Execute: `RATE_LIMIT_EXECUTE_PER_MINUTE` (30) per caller; authentication failures: `RATE_LIMIT_AUTH_FAILURES_PER_MINUTE` (30) per client IP. Limits are in memory per replica |
| Security headers (API) | `Strict-Transport-Security`, `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`, `x-correlation-id` |
| Security headers (web) | HSTS, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, CSP restricting `connect-src` to the API and Entra and everything else to `'self'` (Monaco and fonts are bundled; no CDN); `/config.js` not cached |
| Containers | API and worker run as UID 10001 (non-root); the web image runs `nginx-unprivileged` as UID 101 with a read-only web root |
| Probes | Startup, liveness (`/healthz`) and readiness (`/readyz`) on the API; liveness on worker and web |

## Audit and security monitoring

Security-relevant actions are emitted as structured audit events (logger `contentflow.audit`) to Application Insights:

| Category | Actions |
|---|---|
| Authentication | `authentication.failed`, `authorization.denied` |
| Pipelines | `pipeline.saved`, `pipeline.approved`, `pipeline.approval_rejected`, `pipeline.deleted` |
| Executions | `execution.accepted`, `execution.completed`, `execution.failed`, `execution.cancel_requested`, `execution.cancelled`, `execution.released`, `execution.recovered`, `execution.abandoned` |
| Vaults | `vault.created`, `vault.updated`, `vault.deleted` |

```kusto
AppTraces
| where isnotempty(Properties.audit_action)
| project TimeGenerated, Action = tostring(Properties.audit_action), Outcome = tostring(Properties.audit_outcome),
          Resource = tostring(Properties.audit_resource_id), Caller = tostring(Properties.audit_caller_object_id)
| order by TimeGenerated desc
```

Alert rules (scheduled queries, e-mail with `ALERT_EMAIL`): failed or abandoned executions, recovered executions,
API server errors and spikes in authentication failures. Key Vault audit logs go to Log Analytics. More queries:
[Operations](11-operations.md#monitoring-and-diagnostics).

## Supply chain and delivery

- CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)): library, API and worker tests, `pip-audit`, web
  type check and build, `npm audit` (critical), Bicep build, dependency review on pull requests; CodeQL analysis
  ([`codeql.yml`](../.github/workflows/codeql.yml)).
- Dependencies are pinned to current releases; web dependencies have no open advisories at the time of writing.
- Images are built from source by ACR Tasks in the customer's registry; no third-party images other than the official
  Python, Node, nginx-unprivileged and Playwright-installed Chromium.
- The build context is the repository root. [`.dockerignore`](../.dockerignore) excludes `.env` files, caches,
  `node_modules`, tests and sample outputs at any depth, so local developer settings and keys never reach an image.
  Keep it that way when you add files, and never put credentials in tracked files.
- Re-provisioning keeps the deployed image tags, so infrastructure changes don't roll back application code.

## Enterprise readiness mapping (F-01 to F-16)

The ContentFlow architecture review raised findings F-01 to F-16. Client-specific executors named in the review are not
part of this repository.

| Finding | Status | Implementation | Verification |
|---|---|---|---|
| **F-01** Execution ignores request inputs | Fixed | `pipeline_definition.py` validates `inputs.content` / `inputs.parameters`; `execution_runner.py` passes content to the workflow and fills `${inputs.*}` / `${execution.*}` | API tests for distinct concurrent runs and real workflow input; live: two concurrent runs produced distinct, correctly attributed, execution-scoped outputs |
| **F-02** No authentication or authorization | Fixed | `app/core/auth.py` (Entra validation, roles, allowlist) on every router; caller recorded; app registrations automated; Container Apps authentication as a second layer | `test_security.py`; live: anonymous sweep of 22 routes returned 401; foreign-audience and malformed tokens rejected at the platform; app-only tokens and role checks verified |
| **F-03** Frontend pseudo-authentication | Fixed | MSAL, `AuthGate`, authenticated fetch-based event stream; localStorage token path removed; EasyAuth sign-in before the SPA is served | Live: sign-in required; no content or runtime config served anonymously |
| **F-04** Wildcard CORS with credentials | Fixed at all layers | Allowlist without credentials in the app and at the ingress | `test_security.py::test_cors_*`; live: untrusted origin gets no `Access-Control-Allow-Origin` |
| **F-05** Credentials in pipeline definitions | Fixed (mechanism) | Literal credentials rejected (400) and redacted on read | API tests. **Action for existing deployments:** export pipelines and rotate any credential stored as a literal |
| **F-06** Accepted work not durable | Fixed | Cosmos DB job records with fenced leases, heartbeat, drain/release, expired-lease recovery, max attempts | Runner tests; live: execution survived a revision restart and was handed over between replicas; cancellation across replicas |
| **F-07** Reduce to the required surface | Implemented as options | `DEPLOYMENT_PROFILE=api-only`, `PIPELINE_AUTHORING_ENABLED`, `EXECUTION_ALLOWED_PIPELINES`; internal worker; least-privilege identities | API tests; live role listing |
| **F-08** Secrets out of pipeline definitions | Fixed | Key Vault + `${keyvault:<name>}` resolution, fail-closed | Library tests; live: Key Vault reference resolved; missing secret failed closed |
| **F-09** Private integration boundary | Implemented | `private` mode: workload VNet, internal environment, private endpoints for all PaaS dependencies, created or reused landing-zone hub | [Private mode verification](#private-mode-verification) |
| **F-10** Private-mode infrastructure defects | Fixed | `ailz-integrated` replaced by `private`; single DNS zone group per endpoint; settings as environment variables in private mode; input validation in the preprovision hook; observability created in both modes | `az bicep build`; fresh private deployment |
| **F-11** Completion and replay contract | Fixed | Immutable `executions/<id>/result.json` with URL, ETag, version and SHA-256 stored atomically; replays adopt the artifact; `Idempotency-Key` | Runner tests; live: overwrite refused; idempotent replay and conflict verified |
| **F-12** Data and logging controls | Partially | Redaction, retention (TTL on execution and vault execution records, lifecycle), operator isolation, bounded events, public projection of execution history | Data classification and access reviews remain customer tasks |
| **F-13** AI governance | Directional | Model deployment configurable per environment; deterministic validation recommended as the authority | Evaluation sets and thresholds are workload-specific |
| **F-14** Availability and information disclosure | Fixed | Docs off in production, generic errors with correlation id, body limit, per-caller, execute and auth-failure rate limits, security headers | `test_security.py`; live: docs not served, headers present |
| **F-15** Async execution contract | Fixed | `202 Accepted`, `Location`, `Retry-After`; status resource with outputs and result artifact | API tests; live |
| **F-16** Delivery and operating baseline | Implemented | CI with tests and audits, CodeQL, probes, alert rules, non-root API/worker images, images kept on re-provision | CI definitions; live alert rules and probes |
| Availability configuration | Option | `ENABLE_ZONE_REDUNDANCY` for the environment, Cosmos DB, Storage and registry, with ≥3 replicas per app | Decide before the first deployment |

## Private mode verification

Verified on a fresh `private` deployment (created hub with Bastion and a Windows jumpbox, zone redundancy on; Cosmos DB
single-zone because zone-redundant Cosmos DB capacity wasn't available to the subscription in the region):

| Layer | Check | Result |
|---|---|---|
| From the internet | Storage blob/queue, Key Vault (`ForbiddenByConnection`), Cosmos DB (firewall), App Configuration, AI Foundry (`Public access is disabled`) and registry data-plane requests | All refused |
| From the internet | `api-*` and `web-*` host names of the internal environment | Not resolvable |
| From the hub (jumpbox, over peering) | All private endpoint host names and the environment domain | Resolve to private IPs |
| From the hub | API `/healthz`, `/readyz` 200; anonymous `/api/*` 401; web sign-in redirect; Entra reachable through the NAT gateway | Pass |
| Inside the workload network (Container Apps job, 21 checks) | Private DNS for every dependency; EasyAuth (401 anonymous, app-only token accepted); CORS preflight; blob upload; pipeline saved and approved; execution retrieve → PDF extract → Azure OpenAI summary → blob output through the private endpoints; result artifact; Key Vault reference fails closed | 21/21 |
| Key Vault audit log | `SecretGet` requests | Originate from Container Apps subnet IPs |
| Deployment | `azd up` from outside the network; images pushed over the Entra-only registry endpoint and pulled privately | Pass |

On the basic deployment, Container Apps authentication returned 401 for anonymous requests on all 22 API routes and for
malformed and foreign-audience tokens, left CORS preflight and probes working, and served no web content or runtime
configuration before sign-in.

## Known limitations

| Area | Limitation |
|---|---|
| Rate limiting | Limits are kept in memory per replica, so the effective limit grows with the replica count. Put API Management or Azure Front Door in front of the API for global limits. |
| Uploads | A request must finish within the Container Apps ingress timeout (about 4 minutes); bulk loads belong in storage |
| Registry | Keeps an Entra-only public endpoint for remote builds unless made fully private |
| Experimental executors | Modules under `executors/experimental` (knowledge graph and others) aren't in the catalog and aren't verified end to end |

## Production security checklist

- [ ] Private mode (or an approved exception for basic mode) and egress design agreed with the network team
- [ ] Container Apps authentication enabled (`ENABLE_CONTAINER_APPS_AUTH=true`)
- [ ] App roles assigned to **groups**; Admin limited to break-glass accounts; Reader treated as privileged
- [ ] `PIPELINE_APPROVAL_REQUIRED=true`, `PIPELINE_ALLOW_SELF_APPROVAL=false`
- [ ] Only required workloads in `AUTH_ALLOWED_CLIENT_APP_IDS`; only required origins in `API_ADDITIONAL_CORS_ORIGINS`
- [ ] Vaults limited to pipelines whose authors are trusted for production changes, or `DEPLOYMENT_PROFILE=api-only`
- [ ] All pipeline credentials are Key Vault references; legacy literals rotated
- [ ] App Configuration Data Owner limited to deployment identities
- [ ] Model deployment SKU meets data residency requirements
- [ ] Retention (`EXECUTION_RETENTION_DAYS`) and backup objectives agreed; Key Vault purge protection on
- [ ] Alert e-mail configured; audit queries saved; Key Vault and App Configuration diagnostic logs reviewed
- [ ] Legacy role assignments removed from pre-existing environments
