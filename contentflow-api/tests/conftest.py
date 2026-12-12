"""Shared fixtures. The environment is configured before the app is imported."""

import os

os.environ.update({
    "AZURE_APP_CONFIG_ENDPOINT": "",
    "APPLICATIONINSIGHTS_CONNECTION_STRING": "",
    "ENVIRONMENT": "test",
    "API_DOCS_ENABLED": "false",
    "AUTH_ENABLED": "true",
    "AUTH_TENANT_ID": "11111111-1111-1111-1111-111111111111",
    "AUTH_API_CLIENT_ID": "22222222-2222-2222-2222-222222222222",
    "AUTH_ALLOWED_CLIENT_APP_IDS": "33333333-3333-3333-3333-333333333333,44444444-4444-4444-4444-444444444444",
    "CORS_ALLOW_ORIGINS": "https://web.contentflow.example,*",
    "COSMOS_DB_ENDPOINT": "https://fake-cosmos.documents.azure.com:443/",
    "BLOB_STORAGE_ACCOUNT_NAME": "fakeaccount",
    "BLOB_STORAGE_CONTAINER_NAME": "content",
    "EXECUTION_RUNNER_ENABLED": "false",
    "PIPELINE_APPROVAL_REQUIRED": "true",
    "PIPELINE_ALLOW_SELF_APPROVAL": "false",
    "MAX_REQUEST_BODY_BYTES": "65536",
    "RATE_LIMIT_AUTH_FAILURES_PER_MINUTE": "1000",
    "LOG_LEVEL": "INFO",
})

import pytest
from fastapi.testclient import TestClient

from app import dependencies
from app.core import auth as auth_module
from app.core.auth import EntraTokenValidator, Role, _JwksCache, set_token_validator
from app.core.rate_limit import RateLimiter
from app.services.content_store import ContentStore
from app.services.executor_catalog_service import ExecutorCatalogService
from app.services.pipeline_execution_service import PipelineExecutionService
from app.services.pipeline_service import PipelineService
from app.services.vault_execution_service import VaultExecutionService
from app.services.vault_service import VaultService
from app.settings import get_settings

from tests.fakes import (
    API_CLIENT_ID,
    SPA_CLIENT_ID,
    TENANT_ID,
    WORKLOAD_CLIENT_ID,
    FakeBlobServiceClient,
    FakeCosmos,
    TokenIssuer,
)


class FakeHealthService:
    async def check_all_services(self):
        class _Health:
            def model_dump(self):
                return {"status": "healthy", "services": {}}
        return _Health()


class LocalJwks(_JwksCache):
    def __init__(self, jwks: dict):
        super().__init__("https://unused.invalid/keys")
        self._jwks = jwks
        self.refreshes = 0

    async def _refresh(self) -> None:
        import time
        import jwt
        self.refreshes += 1
        self._keys = {k["kid"]: jwt.PyJWK.from_dict(k) for k in self._jwks["keys"]}
        self._fetched_at = time.monotonic()


@pytest.fixture(scope="session")
def issuer() -> TokenIssuer:
    return TokenIssuer()


@pytest.fixture(autouse=True)
def token_validator(issuer):
    settings = get_settings()
    validator = EntraTokenValidator(
        tenant_id=TENANT_ID,
        audiences=settings.AUTH_AUDIENCES,
        allowed_client_app_ids=[SPA_CLIENT_ID, WORKLOAD_CLIENT_ID],
        required_scope="user_impersonation",
        jwks=LocalJwks(issuer.jwks),
    )
    set_token_validator(validator)
    yield validator
    set_token_validator(None)


@pytest.fixture(autouse=True)
def fresh_rate_limiters(monkeypatch):
    """Rate limit windows are per process; every test starts with empty budgets."""
    monkeypatch.setattr(auth_module, "_caller_limiter", RateLimiter())
    monkeypatch.setattr(auth_module, "_auth_failure_limiter", RateLimiter())
    monkeypatch.setattr(auth_module, "_route_limiters", {})


@pytest.fixture
def cosmos() -> FakeCosmos:
    return FakeCosmos()


@pytest.fixture
def blob_service() -> FakeBlobServiceClient:
    return FakeBlobServiceClient(containers=("content", "vault-docs"))


@pytest.fixture
def content_store(blob_service) -> ContentStore:
    return ContentStore(account_name="fakeaccount", service_client=blob_service, block_size=1024)


@pytest.fixture
def app(cosmos, content_store, monkeypatch):
    import main

    overrides = {
        dependencies.get_pipeline_service: lambda: PipelineService(cosmos),
        dependencies.get_pipeline_execution_service: lambda: PipelineExecutionService(cosmos),
        dependencies.get_executor_catalog_service: lambda: ExecutorCatalogService(cosmos),
        dependencies.get_vault_service: lambda: VaultService(cosmos),
        dependencies.get_vault_execution_service: lambda: VaultExecutionService(cosmos),
        dependencies.get_health_service: lambda: FakeHealthService(),
        dependencies.get_content_store: lambda: content_store,
    }
    main.app.dependency_overrides.update(overrides)

    async def _vault_service():
        return VaultService(cosmos)

    monkeypatch.setattr(dependencies, "get_vault_service", _vault_service)
    yield main.app
    main.app.dependency_overrides.clear()


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def auth(issuer):
    """Build an Authorization header for a caller with the given roles."""

    def _auth(*roles: Role, oid: str = "aaaaaaaa-0000-0000-0000-000000000001", **kwargs) -> dict:
        token = issuer.token(roles=[r.value if isinstance(r, Role) else r for r in roles], oid=oid, **kwargs)
        return {"Authorization": f"Bearer {token}"}

    return _auth


__all__ = ["API_CLIENT_ID"]
