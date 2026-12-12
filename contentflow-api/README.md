# ContentFlow API

FastAPI service that manages pipelines (revisions and approval), the executor catalog and vaults, and runs pipelines
on demand through a durable, Cosmos DB–backed execution runner (`202 Accepted`, idempotency, lease-based recovery,
immutable result artifacts). Every `/api/*` call requires a Microsoft Entra ID token with a ContentFlow app role.

> **Full documentation:** [API reference](../docs/09-api-reference.md) ·
> [Architecture](../docs/02-architecture.md#durable-execution-in-the-api) · [Security](../docs/04-security.md) ·
> [Configuration reference](../docs/12-configuration-reference.md#api-settings) ·
> [Local development](../docs/13-local-development.md#run-the-api)

## Endpoints at a glance

| Area | Routes |
|---|---|
| Probes (anonymous) | `GET /`, `/healthz`, `/readyz` |
| Identity | `GET /api/auth/me` |
| Pipelines | `GET/POST /api/pipelines/`, `GET/DELETE /api/pipelines/{id}`, `POST /api/pipelines/{id}/approve` |
| Executions | `POST /api/pipelines/{id}/execute`, `GET /api/pipelines/executions/{id}`, events (SSE), cancel, result download, history |
| Content | `POST /api/content/uploads` (multipart upload for executions), `GET /api/content/` (browse) |
| Executor catalog | `GET /api/executors/` |
| Vaults | `GET/POST /api/vaults/`, `GET/PUT/DELETE /api/vaults/{id}`, `POST /api/vaults/{id}/content` (upload), executions, crawl checkpoints |
| Health (Reader) | `GET /api/health/` |

The complete list with roles and examples is in the [API reference](../docs/09-api-reference.md#endpoint-summary).
Security, governance, limit and upload settings are read from environment variables only, never from App
Configuration ([details](../docs/09-api-reference.md#settings-that-only-environment-variables-can-set)).

## Run locally

```bash
conda activate contentflow            # Python 3.12+, contentflow-lib installed in editable mode
cd contentflow-api
pip install -r requirements.txt
ENVIRONMENT=development AUTH_ENABLED=false EXECUTION_RUNNER_ENABLED=true \
  uvicorn main:app --port 8090 --reload
```

Point it at Azure resources with the settings described in [Local development](../docs/13-local-development.md).

## Tests

```bash
python -m pytest -q      # in-memory Cosmos DB fake and local token issuer; no Azure access needed
```
