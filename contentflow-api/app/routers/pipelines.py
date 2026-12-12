import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.core.audit import audit
from app.core.auth import Principal, Role, rate_limited, require_roles
from app.dependencies import (
    get_content_store,
    get_execution_runner,
    get_pipeline_execution_service,
    get_pipeline_service,
)
from app.models import (
    EXECUTION_PRIVATE_FIELDS,
    TERMINAL_STATUSES,
    Pipeline,
    PipelineExecution,
    PipelineResource,
    public_execution,
)
from app.services.content_store import BlobNotFoundError, ContentStore
from app.services.pipeline_definition import (
    ExecutionRequestError,
    PipelineDefinitionError,
    redact_pipeline_document,
    resolve_saved_pipeline_references,
    runnable_definition,
    runnable_parameters,
    runnable_yaml,
    validate_execution_inputs,
)
from app.services.pipeline_execution_service import IdempotencyConflictError, PipelineExecutionService
from app.services.pipeline_service import ApprovalError, PipelineService
from app.settings import get_settings

logger = logging.getLogger("contentflow.api.routers.pipelines")

router = APIRouter(prefix="/pipelines", tags=["pipelines"])

ANY_ROLE = (Role.READER, Role.OPERATOR, Role.AUTHOR, Role.APPROVER)
EXECUTION_ROUTE = "/api/pipelines/executions/{execution_id}"

# region API models

class SavePipelineRequest(BaseModel):
    """Request to create a new pipeline"""
    id: Optional[str] = None # Must be provided for update operations
    name: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    yaml: str
    nodes: Optional[List[Any]] = None
    edges: Optional[List[Any]] = None
    tags: Optional[List[str]] = []
    version: Optional[str] = Field(default=None, max_length=64)  # free-text label; kept when omitted on update
    # settings
    enabled: Optional[bool] = True
    timeout: Optional[int] = Field(default=600, ge=1, le=86400)  # in seconds


class ApprovePipelineRequest(BaseModel):
    """Approve a specific revision (must be the current revision)"""
    revision: int = Field(..., ge=1)


class ExecutePipelineRequest(BaseModel):
    """Request to execute a pipeline. See app.services.pipeline_definition for the contract."""
    inputs: Optional[Dict[str, Any]] = None
    configuration: Optional[Dict[str, Any]] = None


class ExecutePipelineResponse(BaseModel):
    """Response for an accepted pipeline execution"""
    execution_id: str
    status: str
    status_url: str
    stream_url: str
    cancel_url: str
    pipeline_revision: Optional[int] = None
    idempotent_replay: bool = False
    message: str

# end region API models

# region helpers

def _feature_guard(enabled: bool, feature: str) -> None:
    if not enabled:
        raise HTTPException(status_code=404, detail=f"{feature} is not enabled in this deployment profile")


def _view(pipeline: Pipeline) -> PipelineResource:
    declared = runnable_parameters(pipeline, get_settings().PIPELINE_APPROVAL_REQUIRED)
    return PipelineResource(**redact_pipeline_document(pipeline.model_dump()), declared_parameters=declared)


async def _get_visible_execution(execution_id: str, principal: Principal,
                                 service: PipelineExecutionService) -> PipelineExecution:
    """Readers see all executions; other callers only the executions they started."""
    execution = await service.get_execution(execution_id)
    if not execution:
        raise HTTPException(status_code=404, detail="Execution not found")
    if not principal.has_role(Role.READER) and execution.created_by != principal.object_id:
        raise HTTPException(status_code=404, detail="Execution not found")
    return execution


def _is_execution_allowed(pipeline: Pipeline, allowed: List[str]) -> bool:
    return not allowed or pipeline.id in allowed or pipeline.name in allowed

# endregion

# region pipeline definitions

@router.get("/", response_model=List[PipelineResource])
@router.get("", response_model=List[PipelineResource], include_in_schema=False)
async def get_pipelines(
    principal: Principal = Depends(require_roles(*ANY_ROLE)),
    service: PipelineService = Depends(get_pipeline_service),
):
    """List all pipelines (credential settings redacted)"""
    return [_view(p) for p in await service.get_pipelines()]


@router.get("/{pipeline_id_or_name}", response_model=PipelineResource)
async def get_pipeline(
    pipeline_id_or_name: str,
    principal: Principal = Depends(require_roles(*ANY_ROLE)),
    service: PipelineService = Depends(get_pipeline_service),
):
    """Get a specific pipeline by ID or by Name (credential settings redacted)"""
    pipeline = await service.get_pipeline_by_id(pipeline_id_or_name)
    if not pipeline:
        pipeline = await service.get_pipeline_by_name(pipeline_id_or_name)
    if not pipeline:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return _view(pipeline)


@router.post("/", response_model=PipelineResource)
@router.post("", response_model=PipelineResource, include_in_schema=False)
async def save_pipeline(
    pipeline_data: SavePipelineRequest,
    principal: Principal = Depends(require_roles(Role.AUTHOR)),
    service: PipelineService = Depends(get_pipeline_service),
):
    """Create or update a pipeline. Changing the definition creates a new draft revision."""
    _feature_guard(get_settings().FEATURE_PIPELINE_AUTHORING_ENABLED, "Pipeline authoring")
    try:
        saved = await service.create_or_save_pipeline(pipeline_data.model_dump(), caller=principal.as_record())
    except PipelineDefinitionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e) if "already exists" in str(e) or "not found" in str(e)
                            else "Invalid pipeline definition")
    audit("pipeline.saved", principal, resource_type="pipeline", resource_id=saved.id,
          revision=saved.revision, yaml_sha256=saved.yaml_sha256)
    return _view(saved)


@router.post("/{pipeline_id}/approve", response_model=PipelineResource)
async def approve_pipeline(
    pipeline_id: str,
    request: ApprovePipelineRequest,
    principal: Principal = Depends(require_roles(Role.APPROVER)),
    service: PipelineService = Depends(get_pipeline_service),
):
    """Approve the current revision of a pipeline for execution"""
    settings = get_settings()
    _feature_guard(settings.FEATURE_PIPELINE_AUTHORING_ENABLED, "Pipeline approval")
    try:
        approved = await service.approve_pipeline(pipeline_id, request.revision, principal.as_record(),
                                                  allow_self_approval=settings.PIPELINE_ALLOW_SELF_APPROVAL)
    except ApprovalError as e:
        audit("pipeline.approval_rejected", principal, outcome="failure", resource_type="pipeline",
              resource_id=pipeline_id, reason=str(e))
        raise HTTPException(status_code=e.status_code, detail=str(e))
    audit("pipeline.approved", principal, resource_type="pipeline", resource_id=pipeline_id,
          revision=approved.approved_revision, yaml_sha256=approved.approved_yaml_sha256)
    return _view(approved)


@router.delete("/{pipeline_id}")
async def delete_pipeline(
    pipeline_id: str,
    principal: Principal = Depends(require_roles(Role.ADMIN)),
    service: PipelineService = Depends(get_pipeline_service),
):
    """Delete a pipeline"""
    _feature_guard(get_settings().FEATURE_PIPELINE_AUTHORING_ENABLED, "Pipeline authoring")
    try:
        success = await service.delete_pipeline_by_id(pipeline_id)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not success:
        raise HTTPException(status_code=404, detail="Pipeline instance not found")
    audit("pipeline.deleted", principal, resource_type="pipeline", resource_id=pipeline_id)
    return {"message": "Pipeline deleted successfully"}

# endregion

# region executions

@router.post("/{pipeline_id}/execute", response_model=ExecutePipelineResponse, status_code=status.HTTP_202_ACCEPTED)
async def execute_pipeline(
    pipeline_id: str,
    request: ExecutePipelineRequest,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key", max_length=200),
    principal: Principal = Depends(require_roles(Role.OPERATOR)),
    _limit: Principal = Depends(rate_limited("execute", "RATE_LIMIT_EXECUTE_PER_MINUTE")),
    pipeline_service: PipelineService = Depends(get_pipeline_service),
    execution_service: PipelineExecutionService = Depends(get_pipeline_execution_service),
):
    """Accept a pipeline execution for durable background processing.

    Returns ``202 Accepted`` with ``Location`` (the execution status resource) and ``Retry-After``.
    Poll the status resource until it reaches a terminal status; the completed record carries the
    result (``outputs``) and the immutable result artifact descriptor (``result_artifact``).
    """
    settings = get_settings()
    pipeline = await pipeline_service.get_pipeline_by_id(pipeline_id)
    if not pipeline or not _is_execution_allowed(pipeline, settings.EXECUTION_ALLOWED_PIPELINES):
        raise HTTPException(status_code=404, detail="Pipeline not found")
    if not pipeline.enabled:
        raise HTTPException(status_code=409, detail="Pipeline is disabled")
    if request.configuration:
        raise HTTPException(status_code=400, detail="configuration overrides are not supported; "
                            "declare ${inputs.<name>} parameters in the pipeline instead")

    yaml_snapshot, revision = runnable_yaml(pipeline, settings.PIPELINE_APPROVAL_REQUIRED)
    if not yaml_snapshot:
        raise HTTPException(status_code=409, detail="Pipeline has no approved revision")

    try:
        runnable = runnable_definition(yaml_snapshot, pipeline.name)
        inputs = validate_execution_inputs(request.inputs, runnable, settings)
        subpipeline_snapshots = await resolve_saved_pipeline_references(
            runnable, pipeline.id, pipeline_service.get_pipeline_by_id, settings.PIPELINE_APPROVAL_REQUIRED,
            allowed_pipelines=settings.EXECUTION_ALLOWED_PIPELINES)
    except (PipelineDefinitionError, ExecutionRequestError) as e:
        raise HTTPException(status_code=400, detail=str(e))

    try:
        execution, created = await execution_service.create_execution(
            pipeline=pipeline,
            yaml_snapshot=yaml_snapshot,
            revision=revision,
            inputs=inputs,
            caller=principal.as_record(),
            idempotency_key=idempotency_key,
            max_attempts=settings.EXECUTION_MAX_ATTEMPTS,
            timeout_seconds=pipeline.timeout,
            subpipeline_snapshots=subpipeline_snapshots,
        )
    except IdempotencyConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))

    if created:
        runner = get_execution_runner()
        if runner:
            runner.notify()
        audit("execution.accepted", principal, resource_type="execution", resource_id=execution.id,
              pipeline_id=pipeline.id, pipeline_revision=revision,
              subpipelines={pid: s["revision"] for pid, s in subpipeline_snapshots.items()},
              content_items=len(inputs["content"]), idempotency_key=bool(idempotency_key))

    status_url = EXECUTION_ROUTE.format(execution_id=execution.id)
    body = ExecutePipelineResponse(
        execution_id=execution.id,
        status=execution.status.value if hasattr(execution.status, "value") else str(execution.status),
        status_url=status_url,
        stream_url=f"{status_url}/stream",
        cancel_url=f"{status_url}/cancel",
        pipeline_revision=execution.pipeline_revision,
        idempotent_replay=not created,
        message=f"Pipeline execution accepted with ID: {execution.id}",
    )
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content=body.model_dump(),
        headers={"Location": status_url, "Retry-After": str(settings.EXECUTION_RETRY_AFTER_SECONDS)},
    )


@router.get("/executions/{execution_id}", response_model=PipelineExecution,
            response_model_exclude=EXECUTION_PRIVATE_FIELDS)
async def get_execution_status(
    execution_id: str,
    principal: Principal = Depends(require_roles(Role.READER, Role.OPERATOR)),
    execution_service: PipelineExecutionService = Depends(get_pipeline_execution_service),
):
    """Get pipeline execution status, and the result once completed"""
    execution = await _get_visible_execution(execution_id, principal, execution_service)
    headers = {}
    if execution.status not in TERMINAL_STATUSES:
        headers["Retry-After"] = str(get_settings().EXECUTION_RETRY_AFTER_SECONDS)
    return JSONResponse(content=public_execution(execution), headers=headers)


@router.get("/executions/{execution_id}/result")
async def get_execution_result(
    execution_id: str,
    principal: Principal = Depends(require_roles(Role.READER, Role.OPERATOR)),
    execution_service: PipelineExecutionService = Depends(get_pipeline_execution_service),
    store: ContentStore = Depends(get_content_store),
):
    """Download the immutable result artifact (``result.json``) of a completed execution"""
    execution = await _get_visible_execution(execution_id, principal, execution_service)
    artifact = execution.result_artifact
    if artifact is None:
        raise HTTPException(status_code=404, detail="Execution has no result artifact")
    try:
        chunks = await store.open_read(artifact.container, artifact.blob_path)
    except BlobNotFoundError:
        raise HTTPException(status_code=404, detail="Result artifact not found")
    return StreamingResponse(
        chunks,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{execution.id}-result.json"'},
    )


@router.get("/executions/{execution_id}/stream")
async def stream_execution_events(
    execution_id: str,
    request: Request,
    principal: Principal = Depends(require_roles(Role.READER, Role.OPERATOR)),
    execution_service: PipelineExecutionService = Depends(get_pipeline_execution_service),
):
    """Stream pipeline execution events using Server-Sent Events (SSE)"""
    await _get_visible_execution(execution_id, principal, execution_service)

    async def event_generator():
        sent = 0
        deadline = asyncio.get_running_loop().time() + 3600
        try:
            while asyncio.get_running_loop().time() < deadline:
                if await request.is_disconnected():
                    return
                execution = await execution_service.get_execution(execution_id)
                if not execution:
                    return
                for event in execution.events[sent:]:
                    yield f"data: {event.model_dump_json()}\n\n"
                sent = len(execution.events)
                if execution.status in TERMINAL_STATUSES:
                    return
                await asyncio.sleep(1)
        except Exception as e:
            logger.error(f"Event stream for {execution_id} failed: {type(e).__name__}")
            error = {"event_type": "error", "error": "Stream error",
                     "timestamp": datetime.now(timezone.utc).isoformat()}
            yield f"data: {json.dumps(error)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.post("/executions/{execution_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_execution(
    execution_id: str,
    principal: Principal = Depends(require_roles(Role.OPERATOR)),
    execution_service: PipelineExecutionService = Depends(get_pipeline_execution_service),
):
    """Request cancellation of a pending or running execution (own executions, or any for admins)"""
    execution = await execution_service.get_execution(execution_id)
    if not execution or (execution.created_by != principal.object_id and not principal.has_role(Role.ADMIN)):
        raise HTTPException(status_code=404, detail="Execution not found")

    result = await execution_service.request_cancel(execution_id, principal.object_id)
    if result == "terminal":
        raise HTTPException(status_code=409, detail="Execution already completed")
    runner = get_execution_runner()
    if result == "cancelling" and runner:
        runner.cancel_local(execution_id)
    audit("execution.cancel_requested", principal, resource_type="execution", resource_id=execution_id, result=result)
    return {"message": f"Execution {result}", "status": result}


@router.get("/{pipeline_id}/executions", response_model=List[PipelineExecution],
            response_model_exclude=EXECUTION_PRIVATE_FIELDS)
async def get_pipeline_executions(
    pipeline_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    principal: Principal = Depends(require_roles(Role.READER, Role.OPERATOR)),
    execution_service: PipelineExecutionService = Depends(get_pipeline_execution_service),
):
    """Get execution history for a pipeline (Readers see all; Operators see their own)"""
    created_by = None if principal.has_role(Role.READER) else principal.object_id
    history = await execution_service.get_execution_history(pipeline_id=pipeline_id, limit=limit, created_by=created_by)
    return JSONResponse(content=[public_execution(execution) for execution in history])

# endregion
