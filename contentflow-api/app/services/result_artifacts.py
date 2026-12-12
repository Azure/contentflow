"""
Immutable, execution-scoped result artifacts.

The terminal result of an execution is written once to
``<container>/<prefix>/<execution_id>/result.json`` with overwrite disabled. If a replayed attempt
finds an artifact already committed for the execution, it adopts that artifact instead of
replacing it, so a committed result can never be overwritten.
"""
import hashlib
import logging
from datetime import datetime, timezone
from typing import Optional

from azure.core.exceptions import ResourceExistsError
from azure.storage.blob import ContentSettings
from azure.storage.blob.aio import BlobServiceClient

from contentflow.utils import get_azure_credential_async

logger = logging.getLogger("contentflow.api.services.result_artifacts")


class ResultArtifactWriter:
    def __init__(self, account_name: str, container: str, prefix: str = "executions",
                 service_client: Optional[BlobServiceClient] = None):
        self.account_name = account_name
        self.container = container
        self.prefix = prefix.strip("/")
        self._client = service_client

    async def _get_client(self) -> BlobServiceClient:
        if self._client is None:
            self._client = BlobServiceClient(
                account_url=f"https://{self.account_name}.blob.core.windows.net",
                credential=await get_azure_credential_async(),
            )
        return self._client

    async def write(self, execution_id: str, payload: bytes) -> dict:
        sha256 = hashlib.sha256(payload).hexdigest()
        blob_path = f"{self.prefix}/{execution_id}/result.json"
        client = await self._get_client()
        blob = client.get_blob_client(self.container, blob_path)
        reused = False
        try:
            result = await blob.upload_blob(
                payload,
                overwrite=False,
                content_settings=ContentSettings(content_type="application/json"),
                metadata={"execution_id": execution_id, "sha256": sha256},
            )
            etag, version_id, size = result.get("etag"), result.get("version_id"), len(payload)
        except ResourceExistsError:
            properties = await blob.get_blob_properties()
            etag, version_id, size = properties.etag, properties.version_id, properties.size
            sha256 = (properties.metadata or {}).get("sha256", sha256)
            reused = True
            logger.warning(f"Result artifact for {execution_id} already committed; adopting the existing artifact")

        return {
            "url": blob.url,
            "container": self.container,
            "blob_path": blob_path,
            "etag": etag,
            "version_id": version_id,
            "size_bytes": size,
            "sha256": sha256,
            "content_type": "application/json",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "reused": reused,
        }

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
