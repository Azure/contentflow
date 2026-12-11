"""Test configuration: settings come from these values, never from .env or App Configuration."""
import os

# Set before any app module is imported; python-dotenv never overrides variables that are already set.
_TEST_ENV = {
    "AZURE_APP_CONFIG_ENDPOINT": "",
    "APPLICATIONINSIGHTS_CONNECTION_STRING": "",
    "COSMOS_DB_ENDPOINT": "https://cosmos.test.documents.azure.com:443/",
    "COSMOS_DB_NAME": "contentflow",
    "STORAGE_ACCOUNT_WORKER_QUEUE_URL": "https://storage.test.queue.core.windows.net",
    "STORAGE_WORKER_QUEUE_NAME": "contentflow-execution-requests",
    "BLOB_STORAGE_ACCOUNT_NAME": "storagetest",
    "PIPELINE_APPROVAL_REQUIRED": "true",
}
os.environ.update(_TEST_ENV)

import pytest  # noqa: E402

from fakes import FakeCosmosClient  # noqa: E402


@pytest.fixture
def cosmos():
    return FakeCosmosClient()


@pytest.fixture
def make_settings():
    from app.settings import WorkerSettings

    def _make(**overrides):
        values = {
            "QUEUE_VISIBILITY_TIMEOUT_SECONDS": 300,
            "QUEUE_MAX_MESSAGES": 1,
            "MAX_TASK_RETRIES": 3,
            "TASK_TIMEOUT_SECONDS": 60,
            "SHUTDOWN_GRACE_SECONDS": 20,
            "DEFAULT_POLLING_INTERVAL_SECONDS": 300,
            "LOCK_TTL_SECONDS": 300,
            "PIPELINE_APPROVAL_REQUIRED": True,
        }
        values.update(overrides)
        return WorkerSettings(**values)

    return _make
