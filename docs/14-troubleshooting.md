# Troubleshooting

Symptoms, causes and fixes for deployment, runtime, pipeline, web UI, worker and local-development problems. Most
entries come from real deployments of ContentFlow. For operational runbooks see [Operations](11-operations.md#runbooks).

## Contents

- [Deployment](#deployment)
- [Private mode](#private-mode)
- [API errors](#api-errors)
- [Pipelines and executors](#pipelines-and-executors)
- [Web UI](#web-ui)
- [Worker and vaults](#worker-and-vaults)
- [Local development](#local-development)
- [Collecting diagnostics](#collecting-diagnostics)

## Deployment

| Symptom | Cause | Fix |
|---|---|---|
| `Not authenticated` / `azd auth login` required | azd isn't signed in, or signed in to another tenant than `az` | `az login --tenant <tenant>` and `azd auth login --tenant-id <tenant>`, or `azd config set auth.useAzCliAuth true` |
| `[entra] ERROR: az rest … failed` in the preprovision hook | The signed-in user can't create app registrations, or `az` is signed in to another tenant | Ask for *Application Developer* or use [existing registrations](03-deployment-guide.md#use-existing-app-registrations) (`ENTRA_SETUP=false`) |
| `[prereqs] ERROR: DEPLOYMENT_MODE=ailz-integrated was replaced…` | The old mode was removed | `azd env set DEPLOYMENT_MODE private` plus `HUB_MODE=existing` and the hub/DNS variables |
| `azd provision --preview` fails with `missing required inputs: entraApiClientId` | Preview resolves parameters before hooks run | Run `azd hooks run preprovision` once, then preview |
| azd prompts for `foundryLocation` | `AZURE_AI_FOUNDRY_LOCATION` isn't set | `azd env set AZURE_AI_FOUNDRY_LOCATION <region>` |
| `InsufficientQuota` on a model deployment | Not enough TPM for the model/SKU in the AI region | Lower `AI_MODEL_CAPACITY` / `AI_CU_*_CAPACITY`, request quota, or choose another `AZURE_AI_FOUNDRY_LOCATION` |
| A model deployment is updated unexpectedly | The deployment exists with a different SKU or capacity | Set the `AI_*` variables to the existing values before provisioning |
| `AuthorizationFailed` creating role assignments | Deployer lacks User Access Administrator | Grant Owner or Contributor + User Access Administrator |
| `RequestDisallowedByPolicy` | An Azure Policy denies a resource or setting | Read the policy name in the error; adjust parameters (mode, SKU, region) or request an exemption |
| `SkuNotAvailable` / `NotAvailableForSubscription` for the jumpbox | VM size restricted in the region | `azd env set JUMPBOX_VM_SIZE <size>` (check `az vm list-skus -l <region> --size <size>`) |
| Cosmos DB `ServiceUnavailable … high demand … zonal redundant (Availability Zones) accounts` | No zone-redundant Cosmos DB capacity for the subscription in the region | Delete the failed account (it stays `Failed` and blocks re-creation), `azd env set COSMOS_ZONE_REDUNDANT false`, `azd up`; or request access at https://aka.ms/cosmosdbquota |
| `DatabaseAccount … is in a failed provisioning state` | Leftover from a failed create | `az cosmosdb delete -n cosmos-<token> -g rg-<env>` then retry |
| Key Vault name conflict (`VaultAlreadyExists`, soft-deleted vault) after `azd down` | Purge protection keeps the deleted vault name for 90 days | Use a new environment name, or recover the vault (`az keyvault recover`); for short-lived environments set `KEY_VAULT_ENABLE_PURGE_PROTECTION=false` |
| Error changing zone redundancy on an existing environment | Zone redundancy can't be changed in place for the environment, Cosmos DB or Storage SKU | Deploy a new environment |
| `ContainerAppOperationError: … Operation expired` on the first deployment | An app couldn't activate (for example the registry wasn't reachable yet) | Re-run `azd up`; the template creates apps with zero replicas until images exist, then `finalize_deployment.py` applies replicas |
| `remote build failed … Local fallback unavailable: the docker service is not running` | The ACR remote build failed; azd then tried local Docker | Read the remote build error above that message (often registry network rules — see [Private mode](#private-mode)); Docker isn't required |
| Apps run the placeholder image after `azd provision` | Images were never deployed | `azd deploy` |
| `azd provision` reverts nothing but role assignments from older versions remain | Removed assignments aren't deleted by ARM | Delete them with `az role assignment delete` |
| No rows in `ContainerAppConsoleLogs` | Ingestion delay, or an old environment using the shared-key log destination with workspace local auth disabled | Wait 10 minutes; re-provision with the current template (Azure Monitor diagnostic setting) |

## Private mode

| Symptom | Cause | Fix |
|---|---|---|
| `denied: client with IP '<ip>' is not allowed access` during `azd deploy` | Registry public access disabled (`ACR_PUBLIC_NETWORK_ACCESS=Disabled`); ACR quick tasks can't use the tasks network bypass | Keep the default (Entra-only public push) or push images from inside the network |
| `Forbidden` writing App Configuration key-values | ARM can't reach a private store from outside the network | Current template doesn't write keys in private mode; settings are environment variables — update the template |
| `AuthorizationFailed` on the hub VNet peering | No permission on the hub | Grant Network Contributor on the hub VNet, or `CONFIGURE_HUB_SIDE=false` and let the platform team create the hub-side peering |
| `ResourceNotFound` for a `privatelink.*` zone | A central DNS zone is missing (often `privatelink.queue.core.windows.net` or `privatelink.services.ai.azure.com`) | Create the zone in the DNS resource group, or omit `EXISTING_PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID` to create zones locally |
| `OperationNotAllowed: Managed disk storage account type change through Virtual Machine 'vm-jump-…' is not allowed` on re-provision | The jumpbox OS disk type was changed outside the template (for example by cost automation that deallocates VMs and downgrades disks); the template declares `StandardSSD_LRS` | With the VM deallocated, set the disk back: `az disk update -g <rg> -n <os-disk> --sku StandardSSD_LRS`, then `azd provision` |
| `VnetAddressSpacesOverlap` | Workload and hub address spaces overlap | Change `VNET_ADDRESS_PREFIX` / subnet prefixes or `HUB_VNET_ADDRESS_PREFIX` |
| Apps fail with name resolution errors for `*.blob.core.windows.net`, `*.documents.azure.com`… | The workload VNet doesn't resolve the private zones | Check zone links (`LINK_VNET_TO_EXISTING_PRIVATE_DNS_ZONES`) or the custom DNS servers (`VNET_DNS_SERVERS`) forward to Azure DNS / the hub resolver |
| `403 … Public network access is disabled` from a dependency | The call is leaving through a public path (wrong DNS) | Same as above; `Resolve-DnsName <host>` from the jumpbox must return a private IP |
| UI unreachable from a corporate network | The environment is internal | Connect through the hub (VPN/ExpressRoute) and make the environment's private DNS zone resolvable, or use Bastion + jumpbox |
| Token validation or sign-in fails behind a firewall | Egress to Entra is blocked | Allow `AzureActiveDirectory` (login.microsoftonline.com) and `AzureMonitor` from the Container Apps subnet |
| Can't read blobs, Cosmos DB items or secrets in the portal | Data planes are private | Work from the jumpbox or another machine in the network |

## API errors

| Status / message | Meaning | Fix |
|---|---|---|
| `401` `Bearer token required` / `invalid_token` | Missing, expired or invalid token; wrong audience or tenant | Request a token for `api://<api-client-id>/user_impersonation` (delegated) or `/.default` (app) from the right tenant |
| `401` from the platform (no JSON body) | Container Apps authentication rejected the token (audience, issuer or client not approved) | Add the client to `AUTH_ALLOWED_CLIENT_APP_IDS` and `azd provision` |
| `403` `Client application is not approved to call this API` | Client ID not allowlisted | As above |
| `403` `Application token carries no ContentFlow role` | Workload has no app role | Assign an app role to its service principal |
| `403` `Token is missing the required scope` | Delegated token for another scope | Request `user_impersonation` |
| `403` on an endpoint | Caller lacks the role | See the [role matrix](09-api-reference.md#role-matrix) |
| `400` literal credential rejected | A secret-like setting holds a literal value | Use `${keyvault:<name>}` or `${ENV_VAR}` |
| `409` pipeline not approved | No approved revision | Approve the current revision |
| `403` approving own revision | Separation of duties | Another Approver approves (or `PIPELINE_ALLOW_SELF_APPROVAL=true` in dev) |
| `400` `Parameters not declared by the pipeline: [...]` | `inputs.parameters` contains names the pipeline doesn't reference | Reference `${inputs.<name>}` in the pipeline or remove the parameter |
| `400` content source/container not allowed, or path rejected | Content items must be `azure_blob` in an allowlisted container without traversal | Use the `content` container (or configure `EXECUTION_ALLOWED_CONTAINERS`) |
| `409` Idempotency-Key conflict | Same key reused with a different request | Use a new key per logical request |
| `413` | Body larger than `MAX_REQUEST_BODY_BYTES` (2 MiB) | Reference content in storage instead of inlining it |
| `429` `Too many failed authentication attempts` / execute rate limit | Rate limits (per IP for failures, per caller for execute) | Wait (`Retry-After`), fix the client |
| `503` `Authentication is not configured` | `AUTH_ENABLED=false` outside development | Enable authentication |
| `503` on `/readyz` | Cosmos DB client or runner not ready | See [Executions stay pending](11-operations.md#executions-stay-pending) |

Every error response includes `x-correlation-id`; search for it in `AppTraces` / `ContainerAppConsoleLogs`.

## Pipelines and executors

| Symptom | Cause | Fix |
|---|---|---|
| `PDF missing required content. Needs either 'content' or 'temp_file_path'` | The extractor didn't receive document bytes | On `content_retriever`, set `include_content_bytes_as_field: true` and `content_field: content` on the extractor, or use a temp file (`use_temp_file_for_content: true`) |
| `Sub-pipeline '<name>' … is not defined` | The step references a pipeline that isn't in the document | Define it under the pipeline's `subpipelines:` key, in the `pipelines:` list or inline, or reference a saved pipeline with `pipeline_id` ([guide](06-pipeline-authoring.md#subpipeline)) |
| Execute returns `400` for a sub-pipeline reference | The referenced saved pipeline doesn't exist, is disabled, has no approved revision, uses `${inputs.*}`, or the references form a cycle | Approve or enable the referenced pipeline, or remove its parameters |
| The pipeline fails to build: unknown edge type or invalid condition | Edge types and conditions are validated when the pipeline is built | Fix the edge or the [expression](06-pipeline-authoring.md#expression-syntax) |
| A condition never matches | Field missing on the item (comparisons with a missing field are false), or a typo in the path | Check the item's `data` in the execution events; see [expression syntax](06-pipeline-authoring.md#expression-syntax) |
| `SecretResolutionError: Failed to resolve Key Vault secret '<name>'` | Secret missing, wrong name, or no access | Create the secret; the workload identity needs *Key Vault Secrets User* (granted on the provisioned vault) |
| AI executor `DeploymentNotFound` | `deployment_name` points at a deployment that doesn't exist | Leave it empty to use `AZURE_OPENAI_DEPLOYMENT_NAME`, or deploy the model |
| AI executor `429` | Throttling | Lower `max_concurrent`, raise capacity |
| `web_scraper` fails to launch a browser | Image built with `INSTALL_BROWSER=false`, or a local environment without a browser | Rebuild with the default `INSTALL_BROWSER=true`; locally run `python -m playwright install chromium` |
| A setting that takes a list behaves oddly (`pii_types`, `entity_types`, `separators`…) | Lists accept a YAML list, a JSON array or comma-separated text; a separator such as `".\n ,"` is now read as comma-separated text | Write lists as YAML lists; use `\n` / `\t` escapes for whitespace separators |
| Output written to an unexpected path | Path templates not using execution scoping | Use `${execution.id}` in `path_template` |

The [Executor reference](07-executor-reference.md) lists known catalog/code discrepancies per executor.

## Web UI

| Symptom | Cause | Fix |
|---|---|---|
| Sign-in loop or `AADSTS50011` (redirect URI mismatch) | Web registration missing the SPA redirect URI or the EasyAuth callback | Re-run `azd provision` (postprovision hook) or add the URIs manually |
| `AADSTS65001` consent required | API scope not pre-authorized for the web app | Pre-authorize the web client or grant admin consent |
| An action is disabled or hidden | Missing role (the UI gates actions on the roles from `GET /api/auth/me`), or **Approve** on your own revision while self-approval is off | Check roles and [What each role can do](05-web-ui-guide.md#what-each-role-can-do); ask another approver |
| An execution from the UI processes none of the selected documents | The pipeline starts with a discovery executor, which finds its own content | Use a pipeline that starts with a content retriever (the *Extract Selected PDFs* template) |
| `Too many requests. Try again in N s.` | Per-caller rate limit (`RATE_LIMIT_PER_MINUTE`, `RATE_LIMIT_EXECUTE_PER_MINUTE`) | Wait; raise the limits for automation callers if needed |
| An upload fails with `413` | File larger than `UPLOAD_MAX_FILE_BYTES` or more than `UPLOAD_MAX_FILES` files | Split the upload, or raise the limits; for bulk loads write to storage directly |
| An upload fails with `409` | A blob with that name already exists in the vault's source path (uploads never overwrite) | Rename the file or delete the existing blob |
| A large upload fails after about 4 minutes | Container Apps ingress request timeout | Upload fewer or smaller files per request, or write to storage directly |
| The YAML editor doesn't load | A proxy or extension blocks the editor's web worker, or a custom CSP removed `worker-src 'self'` | Check the browser console for CSP or worker errors; keep the image's CSP |
| `Network error` / CORS errors in the browser console | The page origin isn't allowlisted | Only the deployed web origin is allowed; add others with `API_ADDITIONAL_CORS_ORIGINS` |
| Changes in the YAML editor don't appear on the canvas | YAML must be applied | Select **Apply Changes** ([tips](05-web-ui-guide.md#tips)) |

## Worker and vaults

| Symptom | Cause | Fix |
|---|---|---|
| New documents aren't processed | Vault disabled, documents outside the watched prefix or older than the checkpoint, polling interval not elapsed | See [The vault isn't processing new documents](11-operations.md#the-vault-isnt-processing-new-documents) |
| A document uploaded right after a vault was created (or while a crawl started) was never processed | Deployments before the checkpoint-overlap fix could skip a blob committed in the same second a crawl started | Update the blob's metadata to change its `Last-Modified` ([reprocess one document](10-worker-and-vaults.md#crawl-checkpoints)) |
| `skipped` vault executions | The vault's pipeline is disabled, has no approved revision (with `PIPELINE_APPROVAL_REQUIRED`), or uses `${inputs.*}` placeholders, which vaults can't supply | Read `status_message`; enable or approve the pipeline, or remove the placeholders |
| A task ends `failed` after several attempts | The pipeline failed `1 + MAX_TASK_RETRIES` times or exceeded `TASK_TIMEOUT_SECONDS` | Read `error` on the record; fix the pipeline or data. Create `<queue>-poison` to keep the failed messages |
| The same document processed twice | A processing worker was stopped mid-task and the task was retried; pipelines must be idempotent | Write outputs with deterministic paths (`${execution.id}` per vault execution) |
| Worker exits at startup | Missing required settings or Cosmos DB containers, or both worker counts are 0 | Read the startup error in `ContainerAppConsoleLogs` |

Details: [Worker and vaults — Failure handling](10-worker-and-vaults.md#failure-handling).

## Local development

| Symptom | Cause | Fix |
|---|---|---|
| API refuses to start: `AUTH_ENABLED=false is only permitted when ENVIRONMENT is development or test` | Security guard | Set `ENVIRONMENT=development` |
| Local API uses deployed operational settings | App Configuration values override environment variables (except the environment-only security settings) | Set `AZURE_APP_CONFIG_ENDPOINT=""` for local runs |
| Unexpected values in the local API | `contentflow-api/.env` is loaded (it doesn't override variables you set) | Set the variables explicitly or edit `.env` |
| Local API runs executions submitted to a shared environment | The runner claims pending executions from the shared Cosmos DB | `EXECUTION_RUNNER_ENABLED=false` when pointing at a shared environment |
| `403` from Cosmos DB / Storage locally | Your identity lacks data-plane roles, or the environment is private | Use the deploying identity or grant roles; private environments need network access |
| Worker processes nothing locally | `NUM_PROCESSING_WORKERS=0` in `.env`, or the vault's pipeline isn't approved | Set it above 0; approve the pipeline |

Setup and commands: [Local development](13-local-development.md).

## Collecting diagnostics

When escalating, collect:

1. azd environment values without secrets: `azd env get-values | grep -v -i password`
2. The failing deployment's operations: `az deployment group list -g rg-<env> --query "[?properties.provisioningState=='Failed']"` and
   `az deployment operation group list -g rg-<env> -n <deployment> --query "[?properties.provisioningState=='Failed'].properties.statusMessage"`
3. App state: Container Apps → Revisions (health, replicas) and `ContainerAppSystemLogs` for the time window
4. For API issues: the `x-correlation-id`, the execution ID and the execution record (`GET /api/pipelines/executions/{id}`)
5. For pipeline issues: the pipeline YAML (credentials are references) and the executor events
