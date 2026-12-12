"""
Pipeline execution models for tracking and managing pipeline runs.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from enum import Enum
from pydantic import BaseModel, Field

from ._base import CosmosBaseModel

class ExecutionStatus(str, Enum):
    """Status of pipeline execution"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

class ExecutorStatus(str, Enum):
    """Status of individual executor execution"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"

class ExecutorOutput(BaseModel):
    """Output from an executor"""
    executor_id: str
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: ExecutorStatus
    data: Optional[Any] = None
    error: Optional[Any] = None
    duration_ms: Optional[float] = None

class PipelineExecutionEvent(BaseModel):
    """Event emitted during pipeline execution"""
    event_type: str
    executor_id: Optional[str] = None
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    data: Optional[Any] = None
    error: Optional[Any] = None
    additional_info: Optional[Any] = None
    status: Optional[str] = None

TERMINAL_STATUSES = (ExecutionStatus.COMPLETED, ExecutionStatus.FAILED, ExecutionStatus.CANCELLED)


class ResultArtifact(BaseModel):
    """Immutable, execution-scoped result artifact written when an execution completes."""
    url: str
    container: str
    blob_path: str
    etag: Optional[str] = None
    version_id: Optional[str] = None
    size_bytes: int
    sha256: str
    content_type: str = "application/json"
    created_at: str
    reused: bool = False


class SubpipelineRevision(BaseModel):
    """A saved pipeline referenced by a ``subpipeline`` step, and the revision frozen for the execution."""
    pipeline_id: str
    name: str
    revision: Optional[int] = None


class PipelineExecution(CosmosBaseModel):
    """Model for tracking pipeline execution state.

    The record is the durable job: it carries the immutable request (inputs and the pipeline
    revision snapshot), the owning runner and its lease, attempts, cancellation requests and the
    terminal result.
    """
    pipeline_id: str
    pipeline_name: str
    status: ExecutionStatus = ExecutionStatus.PENDING
    inputs: Optional[Dict[str, Any]] = None
    configuration: Optional[Dict[str, Any]] = None
    outputs: Optional[Dict[str, Any]] = None
    result_artifact: Optional[ResultArtifact] = None

    # Pipeline revision executed (immutable once accepted)
    pipeline_revision: Optional[int] = None
    pipeline_yaml_sha256: Optional[str] = None
    pipeline_snapshot: Optional[str] = None
    # Saved pipelines referenced by subpipeline steps, frozen when accepted: {pipeline_id: {name, revision, yaml}}
    subpipeline_snapshots: Optional[Dict[str, Dict[str, Any]]] = None
    subpipelines: List[SubpipelineRevision] = Field(default_factory=list)

    # Request identity and idempotency
    idempotency_key: Optional[str] = None
    request_sha256: Optional[str] = None
    caller: Optional[Dict[str, Any]] = None

    # Durable job state
    attempts: int = 0
    max_attempts: int = 3
    lease_owner: Optional[str] = None
    lease_expires_at: Optional[float] = None
    heartbeat_at: Optional[str] = None
    cancel_requested: bool = False
    cancel_requested_by: Optional[str] = None
    timeout_seconds: Optional[float] = None

    # Execution tracking
    queued_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    duration_seconds: Optional[float] = None
    error: Optional[str] = None

    # Executor outputs and events
    executor_outputs: Dict[str, ExecutorOutput] = Field(default_factory=dict)
    events: List[PipelineExecutionEvent] = Field(default_factory=list)
    event_count: int = 0
    events_truncated: bool = False

    # Metadata
    created_by: Optional[str] = None

    class Config:
        populate_by_name = True


# Internal fields that are never returned to API callers
EXECUTION_PRIVATE_FIELDS = {"pipeline_snapshot", "subpipeline_snapshots", "request_sha256"}


def public_execution(execution: PipelineExecution) -> dict:
    """The JSON projection of an execution returned to API callers (internal fields removed)."""
    return execution.model_dump(mode="json", exclude=EXECUTION_PRIVATE_FIELDS)

