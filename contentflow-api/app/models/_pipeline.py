from typing import Dict, List, Any, Optional
from pydantic import BaseModel, Field

from ._base import CosmosBaseModel

class Pipeline(CosmosBaseModel):
    """Model representing a content processing pipeline"""
    
    name: str = Field(..., description="Pipeline name")
    description: Optional[str] = Field(default="", description="Pipeline description")
    yaml: str = Field(default=..., description="Pipeline YAML definition")
    # Visual representation (for UI)
    nodes: Optional[List[Any]] = Field(default=None, description="Pipeline nodes for visual representation")
    edges: Optional[List[Any]] = Field(default=None, description="Pipeline edges for visual representation")
    # Additional fields for pipeline metadata
    created_by: Optional[str] = Field(default=None, description="Creator of the pipeline")
    tags: Optional[List[str]] = Field(default_factory=list, description="Tags associated with the pipeline")
    version: Optional[str] = Field(default="1.0", description="Free-text version label")
    # Settings
    enabled: Optional[bool] = Field(default=True, description="Whether the pipeline is enabled")
    timeout: Optional[int] = Field(default=600, description="Timeout in seconds")
    # Governance: every save creates a new revision; only an approved revision can be executed
    revision: int = Field(default=1, description="Revision number, incremented on every definition change")
    yaml_sha256: Optional[str] = Field(default=None, description="SHA-256 of the current YAML definition")
    updated_by: Optional[str] = Field(default=None, description="Object id of the last author")
    caller: Optional[Dict[str, Any]] = Field(default=None, description="Identity of the last author")
    approval_status: str = Field(default="draft", description="draft | approved (current revision)")
    approved_revision: Optional[int] = Field(default=None, description="Revision approved for execution")
    approved_yaml: Optional[str] = Field(default=None, description="YAML of the approved revision")
    approved_yaml_sha256: Optional[str] = Field(default=None, description="SHA-256 of the approved YAML")
    approved_by: Optional[str] = Field(default=None, description="Object id of the approver")
    approved_at: Optional[str] = Field(default=None, description="Approval timestamp")


class PipelineResource(Pipeline):
    """A pipeline as returned by the API (credentials redacted, derived fields added)."""

    declared_parameters: List[str] = Field(
        default_factory=list,
        description="Names of the ${inputs.<name>} placeholders in the revision that would run "
                    "(the approved revision when approval is required, otherwise the current revision)",
    )
