import logging
import re
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.audit import audit
from app.core.auth import Principal, Role, require_roles

from app.models import (
    Pipeline,
    Vault,
    VaultCreateRequest,
    VaultUpdateRequest,
    VaultExecution,
    VaultCrawlCheckpoint,
)
from app.services import VaultService, PipelineService, VaultExecutionService
from app.services.content_store import ContentStore
from app.services.content_uploads import (
    MULTIPART_FILES_OPENAPI,
    UploadRequestError,
    caller_path_segment,
    receive_files,
)
from app.services.pipeline_definition import (
    PipelineDefinitionError,
    get_pipeline_definition,
    parse_pipeline_yaml,
    resolve_environment_reference,
    runnable_yaml,
)
from app.dependencies import get_content_store, get_vault_service, get_pipeline_service, get_vault_execution_service
from app.settings import get_settings

logger = logging.getLogger("contentflow.api.routers.vaults")

router = APIRouter(prefix="/vaults", tags=["vaults"])

READ_ROLES = (Role.READER, Role.AUTHOR, Role.OPERATOR, Role.APPROVER)
VAULT_SOURCE_EXECUTOR = "azure_blob_input_discovery"
_CONTAINER_NAME = re.compile(r"^(?!.*--)[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
MAX_SOURCE_PREFIX_LENGTH = 512


class VaultUploadedFile(BaseModel):
    container: str
    path: str
    size: int


class VaultUploadFailure(BaseModel):
    filename: str
    error: str
    status: int


class VaultContentUploadResponse(BaseModel):
    vault_id: str
    uploaded: List[VaultUploadedFile]
    failed: List[VaultUploadFailure]


def _internal_error(action: str, e: Exception) -> HTTPException:
    logger.error(f"Failed to {action}: {type(e).__name__}", exc_info=e)
    return HTTPException(status_code=500, detail=f"Failed to {action}")


def _vault_upload_target(pipeline: Pipeline, settings) -> tuple[str, str]:
    """(container, prefix) of the vault's source: the first azure_blob_input_discovery executor of the
    revision the worker runs, which must read from this deployment's storage account."""
    yaml_text, _ = runnable_yaml(pipeline, settings.PIPELINE_APPROVAL_REQUIRED)
    if not yaml_text:
        raise HTTPException(status_code=409, detail="The vault's pipeline has no approved revision")
    try:
        definition = get_pipeline_definition(parse_pipeline_yaml(yaml_text), pipeline.name)
    except PipelineDefinitionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    executor = next((e for e in definition.get("executors") or []
                     if isinstance(e, dict) and e.get("type") == VAULT_SOURCE_EXECUTOR), None)
    if executor is None:
        raise HTTPException(status_code=400, detail=f"The vault's pipeline has no {VAULT_SOURCE_EXECUTOR} "
                                                    "executor to upload content into")
    source = executor.get("settings") or {}
    account = resolve_environment_reference(source.get("blob_storage_account"), settings)
    if not account or account.lower() != (settings.BLOB_STORAGE_ACCOUNT_NAME or "").lower():
        raise HTTPException(status_code=400, detail="The vault's source is not in this deployment's storage "
                                                    "account; upload content to that account directly")
    container = resolve_environment_reference(source.get("blob_container_name"), settings)
    if not container or not _CONTAINER_NAME.fullmatch(container):
        raise HTTPException(status_code=400, detail="The vault's source container is not a valid container name")
    prefix = resolve_environment_reference(source.get("prefix") or "", settings)
    if prefix is None:
        raise HTTPException(status_code=400, detail="The vault's source prefix cannot be resolved")
    prefix = prefix.strip("/")
    if prefix and (len(prefix) > MAX_SOURCE_PREFIX_LENGTH or "\\" in prefix or any(ord(ch) < 32 for ch in prefix)
                   or any(segment in ("", ".", "..") for segment in prefix.split("/"))):
        raise HTTPException(status_code=400, detail="The vault's source prefix is not a valid blob path")
    return container, prefix

#region Vault management endpoints

@router.get("/", response_model=List[Vault])
@router.get("", response_model=List[Vault], include_in_schema=False)
async def list_vaults(
    search: Optional[str] = Query(None, description="Search by name or description"),
    tags: Optional[str] = Query(None, description="Comma-separated tags to filter by"),
    principal: Principal = Depends(require_roles(*READ_ROLES)),
    vault_service: VaultService = Depends(get_vault_service)
):
    """List all vaults with optional filtering"""
      
    try:
        tag_list = tags.split(",") if tags else None
        vaults = await vault_service.list_vaults(search=search, tags=tag_list)
        
        return vaults
    
    except Exception as e:
        raise _internal_error("list vaults", e)


@router.post("/", response_model=Vault, status_code=201)
@router.post("", response_model=Vault, status_code=201, include_in_schema=False)
async def create_vault(
    request: VaultCreateRequest,
    principal: Principal = Depends(require_roles(Role.AUTHOR)),
    vault_service: VaultService = Depends(get_vault_service),
    pipeline_service: PipelineService = Depends(get_pipeline_service)
):
    """Create a new vault"""
    pipeline = await pipeline_service.get_by_id(request.pipeline_id)
    if not pipeline:
        raise HTTPException(status_code=404, detail=f"Pipeline {request.pipeline_id} not found")
    try:
        vault = await vault_service.create_vault(request, pipeline_name=pipeline.get("name"),
                                                 caller=principal.as_record())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Validation error creating vault: {e}")
    except Exception as e:
        raise _internal_error("process the vault request", e)
    audit("vault.created", principal, resource_type="vault", resource_id=vault.id, pipeline_id=request.pipeline_id)
    return vault


@router.get("/{vault_id}", response_model=Vault)
async def get_vault(
    vault_id: str,
    principal: Principal = Depends(require_roles(*READ_ROLES)),
    vault_service: VaultService = Depends(get_vault_service)
):
    """Get a specific vault by ID"""
    try:
        vault = await vault_service.get_vault(vault_id)
        
        if not vault:
            raise HTTPException(status_code=404, detail=f"Vault {vault_id} not found")
        
        return vault
    
    except HTTPException:
        raise
    
    except Exception as e:
        raise _internal_error("process the vault request", e)


@router.put("/{vault_id}", response_model=Vault)
async def update_vault(
    vault_id: str,
    request: VaultUpdateRequest,
    principal: Principal = Depends(require_roles(Role.AUTHOR)),
    vault_service: VaultService = Depends(get_vault_service),
    pipeline_service: PipelineService = Depends(get_pipeline_service)
):
    """Update a vault"""
    
    try:
        vault = await vault_service.update_vault(vault_id, request, caller=principal.as_record())
        
        if not vault:
            raise HTTPException(status_code=404, detail=f"Vault {vault_id} not found")
        audit("vault.updated", principal, resource_type="vault", resource_id=vault_id)
        
        return vault
    
    except HTTPException:
        raise
    
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    
    except Exception as e:
        raise _internal_error("process the vault request", e)


@router.delete("/{vault_id}")
async def delete_vault(
    vault_id: str,
    principal: Principal = Depends(require_roles(Role.ADMIN)),
    vault_service: VaultService = Depends(get_vault_service)
):
    """Delete a vault and all its content"""
    
    try:
        result = await vault_service.delete_vault(vault_id)
        
        if not result:
            raise HTTPException(status_code=404, detail=f"Vault {vault_id} not found")
        audit("vault.deleted", principal, resource_type="vault", resource_id=vault_id)
    
    except HTTPException:
        raise
    except Exception as e:
        raise _internal_error("process the vault request", e)

    return {"message": "Vault deleted successfully"}

@router.post("/{vault_id}/content", status_code=status.HTTP_201_CREATED, response_model=VaultContentUploadResponse,
             openapi_extra=MULTIPART_FILES_OPENAPI)
@router.post("/{vault_id}/content/", status_code=status.HTTP_201_CREATED, response_model=VaultContentUploadResponse,
             include_in_schema=False)
async def upload_vault_content(
    vault_id: str,
    request: Request,
    principal: Principal = Depends(require_roles(Role.AUTHOR, Role.OPERATOR)),
    vault_service: VaultService = Depends(get_vault_service),
    pipeline_service: PipelineService = Depends(get_pipeline_service),
    store: ContentStore = Depends(get_content_store),
):
    """Upload files (multipart/form-data, ``files`` parts) into the vault's source location.

    Files are written to the container and prefix of the first ``azure_blob_input_discovery`` executor of
    the revision the worker runs, never overwriting existing blobs; the worker discovers them on its next
    crawl. Per-file problems (invalid name, too large, name conflict) are reported in ``failed``.
    """
    settings = get_settings()
    vault = await vault_service.get_vault(vault_id)
    if not vault:
        raise HTTPException(status_code=404, detail=f"Vault {vault_id} not found")
    pipeline = await pipeline_service.get_pipeline_by_id(vault.pipeline_id)
    if not pipeline:
        raise HTTPException(status_code=404, detail=f"Pipeline {vault.pipeline_id} of the vault not found")
    container, prefix = _vault_upload_target(pipeline, settings)

    def destination(filename: str) -> tuple[str, str]:
        return container, f"{prefix}/{filename}" if prefix else filename

    try:
        result = await receive_files(
            request.headers, request.stream(), store, destination,
            max_file_bytes=settings.UPLOAD_MAX_FILE_BYTES,
            max_files=settings.UPLOAD_MAX_FILES,
            metadata={"uploaded_by": caller_path_segment(principal.object_id), "vault_id": vault.id},
            all_or_nothing=False,
        )
    except UploadRequestError as e:
        audit("vault.content_uploaded", principal, outcome="failure", resource_type="vault", resource_id=vault.id,
              container=container, reason=e.detail, status_code=e.status_code)
        raise HTTPException(status_code=e.status_code, detail=e.detail)

    audit("vault.content_uploaded", principal, outcome="success" if result.stored else "failure",
          resource_type="vault", resource_id=vault.id, container=container,
          uploaded=len(result.stored), failed=len(result.rejected),
          total_bytes=sum(f.size for f in result.stored), paths=[f.path for f in result.stored])
    return JSONResponse(status_code=status.HTTP_201_CREATED, content={
        "vault_id": vault.id,
        "uploaded": [{"container": f.container, "path": f.path, "size": f.size} for f in result.stored],
        "failed": [{"filename": f.filename, "error": f.error, "status": f.status} for f in result.rejected],
    })

#endregion Vault management endpoints

#region Vault execution endpoints

# Get Vault Executions
@router.get("/executions/{vault_id}", response_model=List[VaultExecution])
async def get_vault_executions(
    vault_id: str,
    start_date: Optional[str] = Query(None, description="Filter executions starting from this date (ISO format)"),
    end_date: Optional[str] = Query(None, description="Filter executions up to this date (ISO format)"),
    principal: Principal = Depends(require_roles(*READ_ROLES)),
    vault_exec_service: VaultExecutionService = Depends(get_vault_execution_service)
):
    """Get a specific vault by ID"""
    try:
        vault_executions = await vault_exec_service.get_vault_executions(vault_id, start_date=start_date, end_date=end_date)
        
        return vault_executions
    
    except HTTPException:
        raise
    
    except Exception as e:
        raise _internal_error("process the vault request", e)

# Get Vault Crawl Checkpoints
@router.get("/crawl-checkpoints/{vault_id}", response_model=List[VaultCrawlCheckpoint])
async def get_vault_crawl_checkpoints(
    vault_id: str,
    principal: Principal = Depends(require_roles(*READ_ROLES)),
    vault_exec_service: VaultExecutionService = Depends(get_vault_execution_service)
):
    """Get crawl checkpoints for a specific vault by ID"""
    try:
        vault_checkpoints = await vault_exec_service.get_vault_crawl_checkpoints(vault_id)
        
        return vault_checkpoints
    
    except HTTPException:
        raise
    
    except Exception as e:
        raise _internal_error("process the vault request", e)

#endregion Vault execution endpoints