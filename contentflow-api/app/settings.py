"""
Application settings for ContentFlow API.

Operational values are resolved from Azure App Configuration (keys prefixed ``contentflow.common.`` or
``contentflow.api.``), then environment variables, then the defaults below. Security, governance,
limit and upload settings (see ``is_environment_only``) are read from environment variables only, so
write access to the configuration store cannot weaken them. Defaults are secure: authentication on,
DEBUG off, interactive docs off, no cross-origin access.
"""
import logging
import os
import typing
from pydantic import BaseModel
from dotenv import load_dotenv, find_dotenv

load_dotenv(find_dotenv('.env'))

logger = logging.getLogger("contentflow.api.settings")

DEVELOPMENT_ENVIRONMENTS = ("development", "dev", "local", "test")

# Settings that only environment variables can set (never Azure App Configuration)
ENVIRONMENT_ONLY_KEYS = frozenset({"ENVIRONMENT", "DEBUG", "API_DOCS_ENABLED", "MAX_REQUEST_BODY_BYTES"})
ENVIRONMENT_ONLY_PREFIXES = ("AUTH_", "CORS_", "PIPELINE_", "FEATURE_", "EXECUTION_", "RATE_LIMIT_", "UPLOAD_")


def is_environment_only(key: str) -> bool:
    """True for security, governance, limit and upload settings, which App Configuration cannot override."""
    return key in ENVIRONMENT_ONLY_KEYS or key.startswith(ENVIRONMENT_ONLY_PREFIXES)


class AppSettings(BaseModel):
    """
    Application settings model.
    """

    # Application settings with defaults
    TITLE: str = "ContentFlow API"
    VERSION: str = "0.2.0"
    DESCRIPTION: str = "ContentFlow API for managing content processing pipelines."

    # Deployment environment. Interactive docs and AUTH_ENABLED=false are only allowed in
    # development environments.
    ENVIRONMENT: str = "production"
    API_DOCS_ENABLED: bool = False

    API_SERVER_HOST: str = "0.0.0.0"
    API_SERVER_PORT: int = 8090
    API_SERVER_WORKERS: int = 1

    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"

    # CORS: explicit origin allowlist. Empty means no cross-origin access; "*" is rejected.
    CORS_ALLOW_ORIGINS: list[str] = []
    CORS_ALLOW_CREDENTIALS: bool = False

    # Request protection
    MAX_REQUEST_BODY_BYTES: int = 2 * 1024 * 1024
    RATE_LIMIT_PER_MINUTE: int = 300
    RATE_LIMIT_EXECUTE_PER_MINUTE: int = 30
    RATE_LIMIT_AUTH_FAILURES_PER_MINUTE: int = 30

    # Microsoft Entra ID authentication
    AUTH_ENABLED: bool = True
    AUTH_TENANT_ID: str = ""
    AUTH_API_CLIENT_ID: str = ""
    AUTH_AUDIENCES: list[str] = []
    AUTH_ALLOWED_CLIENT_APP_IDS: list[str] = []
    AUTH_REQUIRED_SCOPE: str = "user_impersonation"
    AUTH_AUTHORITY_HOST: str = "https://login.microsoftonline.com"

    # Deployment profile (reduce the exposed surface for execute-only deployments)
    FEATURE_VAULTS_ENABLED: bool = True
    FEATURE_PIPELINE_AUTHORING_ENABLED: bool = True

    # Pipeline governance
    PIPELINE_APPROVAL_REQUIRED: bool = True
    PIPELINE_ALLOW_SELF_APPROVAL: bool = False

    # Execution contract and durable runner
    EXECUTION_ALLOWED_PIPELINES: list[str] = []
    EXECUTION_ALLOWED_CONTENT_SOURCE_TYPES: list[str] = ["azure_blob"]
    EXECUTION_ALLOWED_CONTAINERS: list[str] = []
    EXECUTION_MAX_CONTENT_ITEMS: int = 100
    EXECUTION_RUNNER_ENABLED: bool = True
    EXECUTION_RUNNER_CONCURRENCY: int = 4
    EXECUTION_LEASE_SECONDS: int = 60
    EXECUTION_POLL_INTERVAL_SECONDS: float = 2.0
    EXECUTION_MAX_ATTEMPTS: int = 3
    EXECUTION_DRAIN_SECONDS: int = 240
    EXECUTION_RETRY_AFTER_SECONDS: int = 5
    EXECUTION_MAX_EVENTS: int = 300
    EXECUTION_EVENT_MAX_BYTES: int = 16 * 1024
    EXECUTION_INLINE_RESULT_MAX_BYTES: int = 256 * 1024
    EXECUTION_RESULT_CONTAINER: str = ""
    EXECUTION_RESULT_PREFIX: str = "executions"

    # Content uploads (POST /api/content/uploads and POST /api/vaults/{id}/content)
    UPLOAD_MAX_FILE_BYTES: int = 100 * 1024 * 1024
    UPLOAD_MAX_FILES: int = 20

    # Required settings (will be loaded from App Configuration)
    COSMOS_DB_ENDPOINT: str = ""
    COSMOS_DB_NAME: str = "contentflow"

    # Container names in Cosmos DB
    COSMOS_DB_CONTAINER_EXECUTOR_CATALOG: str = "executor_catalog"
    COSMOS_DB_CONTAINER_EXECUTOR_CATALOG_PARTITION_KEY : str = "/id"

    COSMOS_DB_CONTAINER_PIPELINES: str = "pipelines"
    COSMOS_DB_CONTAINER_PIPELINES_PARTITION_KEY: str = "/id"

    COSMOS_DB_CONTAINER_VAULTS: str = "vaults"
    COSMOS_DB_CONTAINER_VAULTS_PARTITION_KEY: str = "/id"

    COSMOS_DB_CONTAINER_BATCH_EXECUTIONS: str = "batch_executions"
    COSMOS_DB_CONTAINER_BATCH_EXECUTIONS_PARTITION_KEY: str = "/id"

    COSMOS_DB_CONTAINER_PIPELINE_EXECUTIONS: str = "pipeline_executions"
    COSMOS_DB_CONTAINER_PIPELINE_EXECUTIONS_PARTITION_KEY: str = "/id"

    # Azure Storage Blob settings
    BLOB_STORAGE_ACCOUNT_NAME: str = ""
    BLOB_STORAGE_CONTAINER_NAME: str = "content"

    # Azure Storage Queue settings
    STORAGE_ACCOUNT_WORKER_QUEUE_URL: str = ""
    STORAGE_WORKER_QUEUE_NAME: str = "contentflow-execution-requests"

    WORKER_ENGINE_API_ENDPOINT: str = "http://localhost:8099"

    # Keys that must have a non-empty value after loading
    _REQUIRED_KEYS: typing.ClassVar[tuple[str, ...]] = ("COSMOS_DB_ENDPOINT", "BLOB_STORAGE_ACCOUNT_NAME")

    def __init__(self, load_external: bool = True, **kwargs):
        """Initialize AppSettings and load configuration from Azure App Configuration"""
        super().__init__(**kwargs)
        if load_external:
            self._load_external_configuration(explicit=set(kwargs))
        self._apply_derived_defaults()

    @property
    def is_development(self) -> bool:
        return self.ENVIRONMENT.strip().lower() in DEVELOPMENT_ENVIRONMENTS

    @property
    def execution_content_container(self) -> str:
        """Container that holds execution input content (uploads and the content browser)."""
        return self.EXECUTION_ALLOWED_CONTAINERS[0] if self.EXECUTION_ALLOWED_CONTAINERS else self.BLOB_STORAGE_CONTAINER_NAME

    @staticmethod
    def _coerce(annotation: typing.Any, raw: typing.Any) -> typing.Any:
        if not isinstance(raw, str):
            return raw
        value = raw.strip()
        if annotation is bool:
            return value.lower() in ("true", "1", "yes", "on")
        if annotation is int:
            return int(value)
        if annotation is float:
            return float(value)
        if typing.get_origin(annotation) is list:
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    def _load_external_configuration(self, explicit: set[str]):
        """Load values from Azure App Configuration (when configured) and environment variables."""
        config_provider = None
        if os.environ.get("AZURE_APP_CONFIG_ENDPOINT", "").strip():
            print("contentflow.api: Loading configuration from contentflow configuration provider...")
            from app.dependencies import get_config_provider
            config_provider = get_config_provider(refresh=True)
        else:
            print("contentflow.api: AZURE_APP_CONFIG_ENDPOINT not set; using environment variables only.")

        for key, field in type(self).model_fields.items():
            if key in explicit:
                continue
            value = None
            if config_provider is not None:
                try:
                    value = config_provider.get_config_value(key, allow_env_vars=False)
                except Exception:
                    value = None
                if is_environment_only(key) and value not in (None, ""):
                    logger.warning(f"Ignoring App Configuration value for '{key}': security, governance and limit "
                                   "settings are read from environment variables only")
                    value = None
            if value in (None, ""):
                value = os.environ.get(key)
            if value in (None, ""):
                continue
            try:
                setattr(self, key, self._coerce(field.annotation, value))
            except (TypeError, ValueError):
                print(f"\033[91mcontentflow.api: Invalid value for configuration key '{key}'; using default.\033[0m")

        missing = [key for key in self._REQUIRED_KEYS if not getattr(self, key)]
        if missing:
            print(f"\033[91mcontentflow.api: Missing required configuration keys: {', '.join(missing)}\033[0m")

    def _apply_derived_defaults(self):
        # Wildcards are never honoured: CORS must be an explicit allowlist.
        self.CORS_ALLOW_ORIGINS = [
            origin.rstrip("/") for origin in self.CORS_ALLOW_ORIGINS
            if origin and origin.strip() != "*" and origin.startswith(("https://", "http://"))
        ]
        if not self.AUTH_AUDIENCES and self.AUTH_API_CLIENT_ID:
            self.AUTH_AUDIENCES = [f"api://{self.AUTH_API_CLIENT_ID}", self.AUTH_API_CLIENT_ID]
        if not self.EXECUTION_ALLOWED_CONTAINERS and self.BLOB_STORAGE_CONTAINER_NAME:
            self.EXECUTION_ALLOWED_CONTAINERS = [self.BLOB_STORAGE_CONTAINER_NAME]
        if not self.EXECUTION_RESULT_CONTAINER:
            self.EXECUTION_RESULT_CONTAINER = self.BLOB_STORAGE_CONTAINER_NAME
        if self.is_development and "API_DOCS_ENABLED" not in os.environ:
            self.API_DOCS_ENABLED = True

    def validate_security(self) -> list[str]:
        """Return configuration errors that must prevent the API from serving requests."""
        errors = []
        if self.AUTH_ENABLED:
            if not self.AUTH_TENANT_ID:
                errors.append("AUTH_TENANT_ID is required when AUTH_ENABLED is true")
            if not self.AUTH_AUDIENCES:
                errors.append("AUTH_API_CLIENT_ID or AUTH_AUDIENCES is required when AUTH_ENABLED is true")
        elif not self.is_development:
            errors.append("AUTH_ENABLED=false is only permitted when ENVIRONMENT is development or test")
        return errors

    def get_cosmos_db_containers(self) -> dict[str, str]:
        """Get a dict of all Cosmos DB container names used by the application"""
        return {
            self.COSMOS_DB_CONTAINER_EXECUTOR_CATALOG: self.COSMOS_DB_CONTAINER_EXECUTOR_CATALOG_PARTITION_KEY,
            self.COSMOS_DB_CONTAINER_PIPELINES : self.COSMOS_DB_CONTAINER_PIPELINES_PARTITION_KEY,
            self.COSMOS_DB_CONTAINER_VAULTS: self.COSMOS_DB_CONTAINER_VAULTS_PARTITION_KEY,
            self.COSMOS_DB_CONTAINER_BATCH_EXECUTIONS: self.COSMOS_DB_CONTAINER_BATCH_EXECUTIONS_PARTITION_KEY,
            self.COSMOS_DB_CONTAINER_PIPELINE_EXECUTIONS: self.COSMOS_DB_CONTAINER_PIPELINE_EXECUTIONS_PARTITION_KEY
        }

    def get_blob_storage_account_details(self) -> dict[str, str]:
        """Get Azure Blob Storage account details"""
        return {
            "account_name": self.BLOB_STORAGE_ACCOUNT_NAME,
            "account_url": f"https://{self.BLOB_STORAGE_ACCOUNT_NAME}.blob.core.windows.net",
            "container_name": self.BLOB_STORAGE_CONTAINER_NAME
        }

    def get_fastapi_attributes(self) -> dict[str, str | bool | None]:
        """
        Set all `FastAPI` class' attributes with the custom values.
        """
        return {
            "title": self.TITLE,
            "version": self.VERSION,
            "debug": self.DEBUG,
            "description": self.DESCRIPTION,
            "docs_url": "/docs" if self.API_DOCS_ENABLED else None,
            "openapi_url": "/openapi.json" if self.API_DOCS_ENABLED else None,
            "redoc_url": "/redoc" if self.API_DOCS_ENABLED else None,
        }

from contentflow.utils import ttl_cache

@ttl_cache(ttl=60 * 10)  # Cache for 10 minutes
def get_settings() -> AppSettings:
    """Get cached AppSettings instance"""

    print("contentflow.api: Loading application settings...")
    return AppSettings()
