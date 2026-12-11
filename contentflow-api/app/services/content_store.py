"""
Content blobs in this deployment's storage account (``BLOB_STORAGE_ACCOUNT_NAME``), accessed with the
workload identity.

Uploads are written as block blobs: data is staged in blocks as it arrives and committed with
``If-None-Match: *``, so an upload never overwrites an existing blob and a file is never held in
memory as a whole. An upload that fails before the commit leaves only uncommitted blocks, which the
storage service discards automatically.
"""
import logging
import uuid
from dataclasses import dataclass
from typing import AsyncIterator, Optional

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
from azure.storage.blob import ContentSettings
from azure.storage.blob.aio import BlobServiceClient

from contentflow.utils import get_azure_credential_async

logger = logging.getLogger("contentflow.api.services.content_store")

DEFAULT_BLOCK_SIZE = 4 * 1024 * 1024


class BlobConflictError(Exception):
    """A blob with the same name already exists; uploads never overwrite."""


class BlobNotFoundError(Exception):
    """The blob or its container does not exist."""


@dataclass
class BlobItem:
    container: str
    path: str
    size: int
    last_modified: Optional[str]
    content_type: Optional[str]

    def as_dict(self) -> dict:
        return {"container": self.container, "path": self.path, "size": self.size,
                "last_modified": self.last_modified, "content_type": self.content_type}


class BlobWriter:
    """Streams one upload into a block blob."""

    def __init__(self, blob_client, content_type: str, metadata: Optional[dict], block_size: int):
        self._blob = blob_client
        self._content_type = content_type
        self._metadata = metadata or {}
        self._block_size = block_size
        self._buffer = bytearray()
        self._blocks: list[str] = []
        self.size = 0

    async def _stage(self, data: bytes) -> None:
        block_id = uuid.uuid4().hex
        try:
            await self._blob.stage_block(block_id, data, length=len(data))
        except ResourceNotFoundError as e:
            raise BlobNotFoundError(f"Container '{self._blob.container_name}' does not exist") from e
        self._blocks.append(block_id)

    async def write(self, data: bytes) -> None:
        self._buffer.extend(data)
        self.size += len(data)
        while len(self._buffer) >= self._block_size:
            chunk = bytes(self._buffer[:self._block_size])
            del self._buffer[:self._block_size]
            await self._stage(chunk)

    async def commit(self) -> None:
        if self._buffer:
            await self._stage(bytes(self._buffer))
            self._buffer.clear()
        try:
            await self._blob.commit_block_list(
                self._blocks,
                content_settings=ContentSettings(content_type=self._content_type),
                metadata=self._metadata,
                match_condition=MatchConditions.IfMissing,
            )
        except (ResourceExistsError, ResourceModifiedError) as e:
            raise BlobConflictError(f"A blob named '{self._blob.blob_name}' already exists") from e
        except ResourceNotFoundError as e:
            raise BlobNotFoundError(f"Container '{self._blob.container_name}' does not exist") from e


class ContentStore:
    def __init__(self, account_name: str, service_client: Optional[BlobServiceClient] = None,
                 block_size: int = DEFAULT_BLOCK_SIZE):
        self.account_name = account_name
        self.block_size = block_size
        self._client = service_client

    async def _get_client(self) -> BlobServiceClient:
        if self._client is None:
            self._client = BlobServiceClient(
                account_url=f"https://{self.account_name}.blob.core.windows.net",
                credential=await get_azure_credential_async(),
            )
        return self._client

    async def writer(self, container: str, path: str, content_type: str,
                     metadata: Optional[dict] = None) -> BlobWriter:
        client = await self._get_client()
        return BlobWriter(client.get_blob_client(container, path), content_type, metadata, self.block_size)

    async def delete(self, container: str, path: str) -> None:
        """Best-effort delete (used to roll back an upload request that failed part-way)."""
        client = await self._get_client()
        try:
            await client.get_blob_client(container, path).delete_blob()
        except Exception as e:
            logger.warning(f"Could not delete blob {container}/{path}: {type(e).__name__}")

    async def list(self, container: str, prefix: str, limit: int, exclude_prefixes: tuple[str, ...] = (),
                   max_scan: int = 10_000) -> tuple[list[BlobItem], bool]:
        """Up to ``limit`` committed blobs under ``prefix``; returns (items, truncated)."""
        client = await self._get_client()
        items: list[BlobItem] = []
        scanned = 0
        try:
            async for blob in client.get_container_client(container).list_blobs(
                    name_starts_with=prefix or None, results_per_page=min(max(limit + 1, 50), 5000)):
                scanned += 1
                if scanned > max_scan:
                    return items, True
                if blob.name.startswith(exclude_prefixes):
                    continue
                if len(items) >= limit:
                    return items, True
                settings = getattr(blob, "content_settings", None)
                items.append(BlobItem(
                    container=container,
                    path=blob.name,
                    size=int(blob.size or 0),
                    last_modified=blob.last_modified.isoformat() if blob.last_modified else None,
                    content_type=getattr(settings, "content_type", None),
                ))
        except ResourceNotFoundError as e:
            raise BlobNotFoundError(f"Container '{container}' does not exist") from e
        return items, False

    async def open_read(self, container: str, path: str) -> AsyncIterator[bytes]:
        """Open a blob for streaming; raises BlobNotFoundError before any data is returned."""
        client = await self._get_client()
        try:
            downloader = await client.get_blob_client(container, path).download_blob()
        except ResourceNotFoundError as e:
            raise BlobNotFoundError(f"Blob '{container}/{path}' does not exist") from e
        return downloader.chunks()

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
