# Local development

This guide covers setting up a workstation to develop and test ContentFlow: the `contentflow` conda environment,
the library in editable mode, running the API, worker and web app locally (with or without Microsoft Entra ID),
pointing a local stack at a deployed basic-mode environment, running the test suites and dependency audits, and the
repository conventions contributors follow.

## Contents

- [Prerequisites](#prerequisites)
- [Create the Python environment](#create-the-python-environment)
- [Choose a backend for local runs](#choose-a-backend-for-local-runs)
- [Run the API](#run-the-api)
- [Run the worker](#run-the-worker)
- [Run the web app](#run-the-web-app)
- [Run pipelines from code](#run-pipelines-from-code)
- [Tests](#tests)
- [Dependency audits](#dependency-audits)
- [Repository conventions](#repository-conventions)
- [Related documents](#related-documents)

## Prerequisites

| Tool | Version | Used for |
|---|---|---|
| Python | 3.12 or later (`requires-python = ">=3.12"`). The `contentflow` conda environment uses 3.12, and the API and worker images use 3.13. | Library, API, worker |
| Conda (Miniconda or Anaconda) | any recent version | The `contentflow` environment used throughout this guide. `venv` works too. |
| Node.js and npm | Node.js 20.19+ or 22.12+ (Vite 8). The web image builds with Node.js 24. | Web app |
| Azure CLI | recent | `az login` provides the developer credential (first in the credential chain), plus Bicep and storage commands |
| Azure Developer CLI (`azd`) | recent | Reading environment values (`azd env get-value`) and deploying |
| Docker | optional | Building the service images locally |
| `jq` | optional | The `curl` examples in the [API reference](09-api-reference.md) |

## Create the Python environment

The library ([`contentflow-lib`](../contentflow-lib/)) is shared by the API and the worker and is installed in editable
mode.

```bash
conda create -n contentflow python=3.12 -y
conda activate contentflow

# From the repository root
pip install -e "contentflow-lib[dev]"            # library + pytest, pytest-asyncio, black, mypy

cd contentflow-api
pip install -r requirements-dev.txt               # API deps; requirements.txt also installs -e ../contentflow-lib
cd ../contentflow-worker
pip install -r requirements.txt                   # worker deps (the library is already installed)
cd ..
```

- `contentflow-api/requirements.txt` refers to the library as `-e ../contentflow-lib`, so run that install from
  `contentflow-api/`.
- The web scraping executor needs a Playwright browser: `python -m playwright install chromium`.
- You can run commands without activating the environment by prefixing them with `conda run -n contentflow`, as the
  test commands below do.

## Choose a backend for local runs

The API and worker always use real Azure data stores: Cosmos DB (accessed with Entra ID; local keys are disabled), Blob
Storage and the Storage queue. The API doesn't create Cosmos DB containers, and the worker validates that they exist.
The practical setup is to point your local services at a **deployed basic-mode environment**, ideally a dedicated
development environment (`azd env new <name>-dev`, then `azd up`).

### Your identity's data-plane access

Locally, the credential chain uses your `az login` identity first. Provisioning grants the **deploying principal**
these data-plane roles:

| Resource | Role assigned to the deployer | Assigned through |
|---|---|---|
| Cosmos DB | Cosmos DB data contributor (custom data-plane role `Cosmos DB SQL Data Contributor`) | `AZURE_PRINCIPAL_ID` (`principalId`) |
| Storage account | Storage Blob Data Contributor, Storage Queue Data Contributor | `deployer()` |
| App Configuration | App Configuration Data Owner | `deployer()` |
| Key Vault | Key Vault Secrets Officer | `deployer()` |
| ContentFlow API | `ContentFlow.Admin` app role (users only, from `ENTRA_DEPLOYER_ROLES`) | `preprovision` hook |
| AI Foundry (OpenAI, Content Understanding) | **none** | Assign yourself **Azure AI User** (or Cognitive Services OpenAI User) on the AI Services account to run AI executors locally |

Other developers need the same assignments. In basic mode, service endpoints are public and protected by Entra ID,
so a workstation can reach them. In **private** mode they're reachable only from inside the network, for example
through the jumpbox or a VPN or ExpressRoute connection to the hub.

> [!CAUTION]
> Local services join the deployed system; they don't run beside it:
> - A local API with `EXECUTION_RUNNER_ENABLED=true` claims **pending executions from the shared Cosmos DB** and runs
>   them with your identity. Set `EXECUTION_RUNNER_ENABLED=false` unless you're working on the runner, and then use a
>   dedicated environment.
> - A local worker consumes messages from the shared queue and crawls enabled vaults.
> - At startup the API syncs `executor_catalog.yaml` into the shared `executor_catalog` container, so executor
>   versions you bump locally become visible to everyone.

Collect the values you need from the azd environment:

```bash
azd env get-values | grep -E '^(COSMOS_DB_ENDPOINT|STORAGE_ACCOUNT_NAME|STORAGE_QUEUE_URL|APP_CONFIG_ENDPOINT|ENTRA_|API_ENDPOINT|AZURE_OPENAI_|AZURE_CONTENT_UNDERSTANDING_|AZURE_KEY_VAULT_URL)'
```

## Run the API

Create `contentflow-api/.env`. It's ignored by git, so never commit it. Leave `AZURE_APP_CONFIG_ENDPOINT` empty:
App Configuration values take precedence over `.env`, and the deployed `CORS_ALLOW_ORIGINS` would block your local web app.

**Option A: development mode without Entra ID.** Fastest. Every request runs as a local Admin principal.

```dotenv
ENVIRONMENT=development
AUTH_ENABLED=false
LOG_LEVEL=DEBUG
AZURE_APP_CONFIG_ENDPOINT=
COSMOS_DB_ENDPOINT=https://<cosmos-account>.documents.azure.com:443/
BLOB_STORAGE_ACCOUNT_NAME=<storage-account>
BLOB_STORAGE_CONTAINER_NAME=content
STORAGE_ACCOUNT_WORKER_QUEUE_URL=https://<storage-account>.queue.core.windows.net/
CORS_ALLOW_ORIGINS=http://localhost:8080
EXECUTION_RUNNER_ENABLED=false
WORKER_ENGINE_API_ENDPOINT=http://localhost:8099
# Executors (from azd outputs)
AZURE_OPENAI_ENDPOINT=<azure-openai-endpoint>
AZURE_OPENAI_DEPLOYMENT_NAME=<chat-deployment>
AZURE_CONTENT_UNDERSTANDING_ENDPOINT=<content-understanding-endpoint>
AZURE_KEY_VAULT_URL=https://<key-vault>.vault.azure.net/
```

**Option B: real Entra ID tokens.** Exercises roles, approval and separation of duties exactly as in Azure. Use
the deployed registrations. The web SPA registration already allows `http://localhost:8080` and
`http://localhost:5173` as redirect URIs.

```dotenv
ENVIRONMENT=development          # keeps /docs available; authentication stays on
AUTH_ENABLED=true
AUTH_TENANT_ID=<tenant-id>                       # ENTRA_TENANT_ID
AUTH_API_CLIENT_ID=<api-client-id>               # ENTRA_API_CLIENT_ID
AUTH_ALLOWED_CLIENT_APP_IDS=<web-client-id>      # ENTRA_WEB_CLIENT_ID (+ any tool client IDs)
# ... plus the data store and executor settings from Option A
```

Start the API from `contentflow-api/`:

```bash
cd contentflow-api
python main.py                                    # host/port from API_SERVER_HOST/PORT (0.0.0.0:8090); auto-reload when DEBUG=true in development
# or
uvicorn main:app --reload --port 8090
```

Then check it:

```bash
curl -s http://localhost:8090/healthz            # {"status":"ok"}
curl -s http://localhost:8090/readyz             # ready once Cosmos DB is connected
# Swagger UI (development environments only): http://localhost:8090/docs
```

On startup the API validates its security configuration and refuses `AUTH_ENABLED=false` outside development.
It then connects to Cosmos DB, ensures the blob container exists, syncs the executor catalog and, if enabled,
starts the execution runner. Startup errors are logged without stopping the process, so `/readyz` returns `503`
until Cosmos DB is reachable.

## Run the worker

Create `contentflow-worker/.env`. Start from [`.env.example`](../contentflow-worker/.env.example). For local
debugging, lower the worker counts to one of each, as below.

```dotenv
AZURE_APP_CONFIG_ENDPOINT=
COSMOS_DB_ENDPOINT=https://<cosmos-account>.documents.azure.com:443/
COSMOS_DB_NAME=contentflow
BLOB_STORAGE_ACCOUNT_NAME=<storage-account>
STORAGE_ACCOUNT_WORKER_QUEUE_URL=https://<storage-account>.queue.core.windows.net
STORAGE_WORKER_QUEUE_NAME=contentflow-execution-requests
NUM_PROCESSING_WORKERS=1
NUM_SOURCE_WORKERS=1
QUEUE_MAX_MESSAGES=1
DEFAULT_POLLING_INTERVAL_SECONDS=60
LOG_LEVEL=DEBUG
# Executors: same AZURE_OPENAI_*, AZURE_CONTENT_UNDERSTANDING_*, AZURE_KEY_VAULT_URL values as the API
```

```bash
cd contentflow-worker
python main.py
curl -s http://localhost:8099/health
curl -s http://localhost:8099/status | jq
```

The worker first validates its settings, Cosmos DB access and containers, and queue access. It exits if a check
fails. To focus on one side, set `NUM_SOURCE_WORKERS=0` (process only) or `NUM_PROCESSING_WORKERS=0` (discover only).
For how the worker works, see [Worker and vaults](10-worker-and-vaults.md).

## Run the web app

```bash
cd contentflow-web
npm ci
cp .env.example .env
npm run dev                     # Vite dev server on http://localhost:8080
```

Configure `.env` for the API you call:

| Scenario | `.env` |
|---|---|
| Local API in development mode (Option A) | `VITE_API_BASE_URL=http://localhost:8090/api/` and `VITE_AUTH_ENABLED=false` |
| Local API with Entra ID (Option B) | `VITE_API_BASE_URL=http://localhost:8090/api/`, `VITE_ENTRA_TENANT_ID=<ENTRA_TENANT_ID>`, `VITE_ENTRA_CLIENT_ID=<ENTRA_WEB_CLIENT_ID>`, `VITE_ENTRA_API_SCOPE=<ENTRA_API_SCOPE>` |
| Deployed API (basic mode) | `VITE_API_BASE_URL=https://<api-host>/api/` plus the three `VITE_ENTRA_*` values. Allow the local origin first: `azd env set API_ADDITIONAL_CORS_ORIGINS http://localhost:8080` and `azd provision`. |

`VITE_ENTRA_AUTHORITY_HOST` is optional (default `https://login.microsoftonline.com`). In containers these values come
from `/config.js` instead. See the [Configuration reference](12-configuration-reference.md#web-runtime-configuration).

Other scripts: `npm run build` (production bundle in `dist/`), `npm run build:dev`, `npm run preview` and `npm run lint`.

## Run pipelines from code

You can run pipelines directly with the library, without the API or worker. This is useful for executor development
and for the [samples](../contentflow-lib/samples/), which read `contentflow-lib/samples/.env` (template:
[`samples/.env.example`](../contentflow-lib/samples/.env.example)):

```bash
cd contentflow-lib/samples/01-simple
python run.py
```

See [Pipeline authoring](06-pipeline-authoring.md) and [Custom executors](08-custom-executors.md).

## Tests

Run these before you open a pull request. The results shown were observed on this branch.

| Suite | Command (from the folder shown) | Observed result |
|---|---|---|
| Library (`contentflow-lib/`) | `conda run -n contentflow python -m pytest -q` | 180 passed |
| API (`contentflow-api/`) | `conda run -n contentflow python -m pytest -q` | 207 passed |
| Worker (`contentflow-worker/`) | `conda run -n contentflow python -m pytest -q` (install `requirements-dev.txt`) | 66 passed |
| Web type check (`contentflow-web/`) | `npx tsc -b --noEmit` | exit code 0 |
| Web lint (`contentflow-web/`) | `npm run lint` | 0 errors |
| Web build (`contentflow-web/`) | `npm run build` | build succeeds |
| Bicep (repository root) | `az bicep build --file infra/bicep/main.bicep --stdout > /dev/null` | – |
| Terraform (`infra/terraform/`) | `terraform fmt -check -recursive && terraform init -backend=false && terraform validate` | `Success! The configuration is valid.` |

To run a subset, use pytest selectors, for example `python -m pytest -q tests/test_security.py` or
`python -m pytest -q -k idempotency`. None of the Python suites need Azure access: the API and worker tests use
in-memory fakes (Cosmos DB, Blob Storage, queues), and the library tests mock their clients.

### API test conventions

[`contentflow-api/tests/`](../contentflow-api/tests/) holds these suites: security
([`test_security.py`](../contentflow-api/tests/test_security.py)), pipeline governance and the execution contract
([`test_pipelines_api.py`](../contentflow-api/tests/test_pipelines_api.py)), runner durability
([`test_execution_runner.py`](../contentflow-api/tests/test_execution_runner.py)), content uploads
([`test_content_api.py`](../contentflow-api/tests/test_content_api.py)) and vaults
([`test_vaults_api.py`](../contentflow-api/tests/test_vaults_api.py)).

- **Environment before import.** [`conftest.py`](../contentflow-api/tests/conftest.py) sets every environment variable
  (`ENVIRONMENT=test`, `AUTH_ENABLED=true`, fake tenant and client IDs, `EXECUTION_RUNNER_ENABLED=false`,
  `AZURE_APP_CONFIG_ENDPOINT=""`, and so on) **before** importing the app. Settings are cached and the FastAPI app is
  built at import time. New test modules must rely on `conftest.py` and must not import `main` first.
- **Fakes** ([`tests/fakes.py`](../contentflow-api/tests/fakes.py)):
  - `FakeCosmos` is an in-memory Cosmos DB that supports the SQL subset the services use, plus conditional patch with
    filter predicates (returning `412` when a predicate fails), so lease fencing is tested for real.
  - `TokenIssuer` signs Entra-like RS256 tokens with a local key and serves the JWKS. `LocalJwks` in `conftest.py`
    feeds it to the real `EntraTokenValidator`.
  - `EchoPipeline` and `FakeArtifactWriter` stand in for workflows and Blob Storage in runner tests.
- **Fixtures:** `client` (a `TestClient` with service dependencies overridden), `cosmos`, `issuer`, and
  `auth(*roles, oid=...)`, which builds an `Authorization` header:

```python
from app.core.auth import Role

def test_reader_cannot_save_pipelines(client, auth):
    response = client.post("/api/pipelines/", headers=auth(Role.READER), json={"name": "x", "yaml": "pipeline: {}"})
    assert response.status_code == 403
```

## Dependency audits

The repository has no CI workflows. Run the [tests](#tests) and these audits locally before you open a pull request
or change a dependency:

```bash
# Python packages installed in the contentflow environment (the editable library is skipped)
conda run -n contentflow python -m pip install pip-audit
conda run -n contentflow python -m pip_audit --skip-editable --vulnerability-service osv

# Web production dependencies
cd contentflow-web && npm audit --omit=dev --audit-level=critical
```

`pip-audit` also reports `pip` and `setuptools` in the environment itself; upgrade them with
`python -m pip install --upgrade pip setuptools`. Deployment is done with `azd` (see the
[Deployment guide](03-deployment-guide.md)).

## Repository conventions

- **Bump the executor's catalog `version` whenever you change its entry** in
  [`executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml), including settings, descriptions and UI
  metadata. The API syncs a definition into Cosmos DB only when it's new or its `version` changed. Otherwise deployed
  environments keep serving the old definition. See [Custom executors](08-custom-executors.md).
- **Never put credentials in pipelines, samples or code.** Settings named like `api_key`, `account_key`, `password`,
  `sas_token`, `connection_string` or `token` must use `${keyvault:<secret-name>}` (preferred) or `${ENV_VAR}`. The
  API rejects literal values, and the library redacts them in logs. `.env` files are git-ignored. Keep it that way.
- **Secure defaults.** New API settings are `AppSettings` fields with safe defaults. They're automatically overridable
  from the environment and App Configuration. If a deployment needs a different value, add it to `apiSettings` or
  `workerSettings` in [`main.bicep`](../infra/bicep/main.bicep) (environment variable plus App Configuration key in basic
  mode), or to `apiSecurityEnvironmentVariables` for security settings (environment variable only), **and** to the
  matching locals in Terraform's [`apps.tf`](../infra/terraform/apps.tf) (`api_settings`, `worker_settings`,
  `api_security_settings`). A new azd variable goes into both `main.parameters.json` and `main.tfvars.json`. Document
  it in the [Configuration reference](12-configuration-reference.md).
- **Authorization on every route.** New routers must depend on `require_roles(...)` (or `get_current_principal`). The
  security suite asserts that every `/api` route rejects anonymous callers.
- **Tests with fakes, not live services.** Extend `FakeCosmos` or `TokenIssuer` rather than calling Azure from tests.
- **Errors.** Raise `HTTPException` with a generic, non-sensitive `detail`. Never include exception text that might
  contain secrets. `redact_text` is available for messages that must carry external errors.
- **Keep the docs current.** Update the relevant file in [`docs/`](README.md) with behavior changes.
- **Releases.** Releases are `vX.Y.Z` tags on `main` with a GitHub release. Before tagging, set the same version in
  [`pyproject.toml`](../contentflow-lib/pyproject.toml) (and the `contentflow` entry in `uv.lock`),
  `VERSION` in [`settings.py`](../contentflow-api/app/settings.py), the worker's root endpoint in
  [`api.py`](../contentflow-worker/app/api.py), [`package.json`](../contentflow-web/package.json)
  (`npm version X.Y.Z --no-git-tag-version`) and `metadata.template` in [`azure.yaml`](../azure.yaml).

## Related documents

- [Architecture](02-architecture.md): components and repository structure
- [REST API reference](09-api-reference.md) and [Worker and vaults](10-worker-and-vaults.md)
- [Configuration reference](12-configuration-reference.md): every setting used in `.env` files
- [Custom executors](08-custom-executors.md): building and testing executors
- [Troubleshooting](14-troubleshooting.md)
