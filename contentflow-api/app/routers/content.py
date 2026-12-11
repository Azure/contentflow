"""
Execution input content: upload files for pipeline executions and browse the execution content
container (the first of ``EXECUTION_ALLOWED_CONTAINERS``). Items returned by the upload can be passed
unchanged in ``inputs.content`` of ``POST /api/pipelines/{id}/execute``.
"""
import logging
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.audit import audit
from app.core.auth import Principal, Role, require_roles
from app.dependencies import get_content_store
from app.services.content_store import BlobNotFoundError, ContentStore
from app.services.content_uploads import (
    MULTIPART_FILES_OPENAPI,
    UploadRequestError,
    caller_path_segment,
    receive_files,
)
from app.settings import get_settings

logger = logging.getLogger("contentflow.api.routers.content")

router = APIRouter(prefix="/content", tags=["content"])

MAX_PREFIX_LENGTH = 1024


class UploadedContentIdentifier(BaseModel):
    source_type: str
    container: str
    path: str
    filename: str


class UploadedContentItem(BaseModel):
    id: UploadedContentIdentifier
    size: int


class ContentUploadResponse(BaseModel):
    items: List[UploadedContentItem]


class ContentListItem(BaseModel):
    container: str
    path: str
    size: int
    last_modified: Optional[str] = None
    content_type: Optional[str] = None


class ContentListResponse(BaseModel):
    items: List[ContentListItem]
    truncated: bool


def validate_prefix(prefix: str) -> str:
    """A relative blob name prefix without traversal; '' lists the whole container."""
    if not prefix:
        return ""
    if (len(prefix) > MAX_PREFIX_LENGTH or "\\" in prefix or prefix.startswith("/")
            or any(ord(ch) < 32 for ch in prefix)):
        raise HTTPException(status_code=400, detail="prefix must be a relative blob path")
    if any(segment in (".", "..") for segment in prefix.split("/")):
        raise HTTPException(status_code=400, detail="prefix must not traverse outside the container")
    return prefix


@router.get("/", response_model=ContentListResponse)
@router.get("", response_model=ContentListResponse, include_in_schema=False)
async def list_content(
    prefix: str = Query(default="", max_length=MAX_PREFIX_LENGTH, description="Blob name prefix"),
    limit: int = Query(default=100, ge=1, le=500),
    principal: Principal = Depends(require_roles(Role.READER, Role.OPERATOR)),
    store: ContentStore = Depends(get_content_store),
):
    """List blobs in the execution content container (execution result artifacts excluded)."""
    settings = get_settings()
    container = settings.execution_content_container
    exclude: tuple[str, ...] = ()
    if container == settings.EXECUTION_RESULT_CONTAINER:
        exclude = (f"{settings.EXECUTION_RESULT_PREFIX.strip('/')}/",)
    try:
        items, truncated = await store.list(container, validate_prefix(prefix), limit, exclude_prefixes=exclude)
    except BlobNotFoundError:
        raise HTTPException(status_code=404, detail="Content container not found")
    return {"items": [item.as_dict() for item in items], "truncated": truncated}


@router.post("/uploads", status_code=status.HTTP_201_CREATED, response_model=ContentUploadResponse,
             openapi_extra=MULTIPART_FILES_OPENAPI)
@router.post("/uploads/", status_code=status.HTTP_201_CREATED, response_model=ContentUploadResponse,
             include_in_schema=False)
async def upload_content(
    request: Request,
    principal: Principal = Depends(require_roles(Role.OPERATOR)),
    store: ContentStore = Depends(get_content_store),
):
    """Upload files (multipart/form-data, one or more ``files`` parts) for pipeline executions.

    Each file is stored at ``uploads/<caller-object-id>/<uuid>/<file-name>`` in the execution content
    container without overwriting. Any invalid, oversized or conflicting file rejects the whole request.
    """
    settings = get_settings()
    container = settings.execution_content_container
    owner = caller_path_segment(principal.object_id)

    def destination(filename: str) -> tuple[str, str]:
        return container, f"uploads/{owner}/{uuid.uuid4()}/{filename}"

    try:
        result = await receive_files(
            request.headers, request.stream(), store, destination,
            max_file_bytes=settings.UPLOAD_MAX_FILE_BYTES,
            max_files=settings.UPLOAD_MAX_FILES,
            metadata={"uploaded_by": owner},
            all_or_nothing=True,
        )
    except UploadRequestError as e:
        audit("content.uploaded", principal, outcome="failure", resource_type="content", resource_id=container,
              reason=e.detail, status_code=e.status_code)
        raise HTTPException(status_code=e.status_code, detail=e.detail)

    audit("content.uploaded", principal, resource_type="content", resource_id=container,
          files=len(result.stored), total_bytes=sum(f.size for f in result.stored),
          paths=[f.path for f in result.stored])
    items = [
        {"id": {"source_type": "azure_blob", "container": f.container, "path": f.path, "filename": f.filename},
         "size": f.size}
        for f in result.stored
    ]
    return JSONResponse(status_code=status.HTTP_201_CREATED, content={"items": items})
