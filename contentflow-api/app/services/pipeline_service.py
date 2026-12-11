from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid
import logging

from .base_service import BaseService
from .pipeline_definition import check_secret_policy, sha256_text
from app.models import Pipeline
from app.database.cosmos import CosmosDBClient

logger = logging.getLogger("contentflow.api.services.pipeline_service")

# Fields of earlier API versions that are no longer part of the pipeline resource
_RETIRED_FIELDS = ("retries", "retry_delay")

class ApprovalError(Exception):
    """Approval was rejected (stale revision or separation-of-duties violation)."""

    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


class PipelineService(BaseService):
    """Service for managing pipeline operations"""
    
    def __init__(self, cosmos: CosmosDBClient, container_name: str = "pipelines"):
        super().__init__(cosmos, container_name)
    
    async def get_pipelines(self) -> List[Pipeline]:
        """List all pipelines from configuration"""
        result = await self.list_all()
        
        pipelines = [Pipeline(**item) for item in result]
        return pipelines
    
    async def get_pipeline_by_id(self, pipeline_id: str) -> Optional[Pipeline]:
        """Get pipeline definition from config by id"""
        result = await self.get_by_id(pipeline_id)
        if result:
            return Pipeline(**result)
        return None
    
    async def get_pipeline_by_name(self, pipeline_name: str) -> Optional[Pipeline]:
        """Get pipeline definition from config by name"""
        
        query = "SELECT TOP 1 * FROM c WHERE c.name=@name"
        params = [{"name": "@name", "value": pipeline_name}]
        pipelines = await self.query(query, params)
        if pipelines:
            result = pipelines[0]
            return Pipeline(**result)
        
        return None
    
    async def create_pipeline(self, pipeline_data: Dict[str, Any], caller: Optional[Dict[str, Any]] = None) -> Pipeline:
        """Create a pipeline instance based on configuration"""
        caller = caller or {}
        
        # check is a pipeline with the same name already exists
        existing = await self.get_pipeline_by_name(pipeline_data.get("name"))
        if existing:
            raise ValueError(f"A pipeline with the name '{pipeline_data.get('name')}' already exists.")
        
        # Generate unique ID if not provided
        pipeline_id = f"{pipeline_data.get('name')}_{uuid.uuid4().hex[:8]}"
        pipeline_id = pipeline_id.replace(" ", "_").lower()
        
        pipeline = Pipeline(
            id=pipeline_id,
            name=pipeline_data.get("name"),
            description=pipeline_data.get("description", ""),
            yaml=pipeline_data.get("yaml"),
            nodes=pipeline_data.get("nodes", []),
            edges=pipeline_data.get("edges", []),
            created_by=caller.get("object_id"),
            updated_by=caller.get("object_id"),
            caller=caller or None,
            tags=pipeline_data.get("tags", []),
            enabled=pipeline_data.get("enabled", True),
            timeout=pipeline_data.get("timeout", 600),
            version=pipeline_data.get("version") or "1.0",
            revision=1,
            yaml_sha256=sha256_text(pipeline_data.get("yaml")),
            approval_status="draft",
        )
        
        result = await self.create(pipeline.model_dump())
        return Pipeline(**result)
    
    async def create_or_save_pipeline(self, pipeline_data: Dict[str, Any], caller: Optional[Dict[str, Any]] = None) -> Pipeline:
        """Create or update a pipeline after enforcing the definition and secret policy."""
        
        logger.debug(f"Creating or saving pipeline {pipeline_data.get('name', '')}...")
        check_secret_policy(pipeline_data.get("yaml"), pipeline_data.get("nodes"))
        
        try:
            # check is a pipeline with the same name already exists
            pipeline_id = pipeline_data.get("id")
            if pipeline_id:
                
                logger.debug(f"Updating existing pipeline with ID: {pipeline_id}")
                
                # update existing
                return await self.update_by_id(pipeline_id=pipeline_id,
                                               update_data=pipeline_data,
                                               caller=caller)
            else:
                logger.debug(f"Creating new pipeline with name: {pipeline_data.get('name', '')}")
                return await self.create_pipeline(pipeline_data, caller=caller)
        except Exception as e:
            logger.error(f"Error in create_or_save_pipeline: {str(e)}")
            logger.exception(e)
            raise e
    
    async def update_by_id(self, pipeline_id: str, update_data: Dict[str, Any], caller: Optional[Dict[str, Any]] = None) -> Pipeline:
        """Update a pipeline. A changed definition creates a new draft revision that must be re-approved."""
        existing = await self.get_by_id(pipeline_id)
        if not existing:
            raise ValueError("Pipeline not found")
        caller = caller or {}
        
        # Identity, revision and approval fields cannot be set by callers
        allowed_updates = ["name", "description", "yaml", "nodes", "edges",
                           "tags", "version", "enabled", "timeout"]

        for key, value in update_data.items():
            if key in allowed_updates and not (key == "version" and value is None):
                existing[key] = value
        for key in _RETIRED_FIELDS:
            existing.pop(key, None)
        
        new_sha256 = sha256_text(existing.get("yaml"))
        if new_sha256 != existing.get("yaml_sha256"):
            existing["revision"] = int(existing.get("revision") or 1) + (1 if existing.get("yaml_sha256") else 0)
            existing["yaml_sha256"] = new_sha256
            existing["approval_status"] = "draft"
        existing["updated_by"] = caller.get("object_id")
        existing["caller"] = caller or None
        existing["updated_at"] = datetime.now(timezone.utc).isoformat()
                
        updated = await self.update(existing)
        return Pipeline(**updated)

    async def approve_pipeline(self, pipeline_id: str, revision: int, caller: Dict[str, Any],
                               allow_self_approval: bool = False) -> Pipeline:
        """Approve the current revision for execution (author and approver must differ)."""
        existing = await self.get_by_id(pipeline_id)
        if not existing:
            raise ApprovalError("Pipeline not found", status_code=404)
        current = Pipeline(**existing)
        if revision != current.revision:
            raise ApprovalError(f"Revision {revision} is not the current revision ({current.revision})")
        if current.yaml_sha256 != sha256_text(current.yaml):
            raise ApprovalError("Pipeline definition changed without a revision update; save it again")
        author = current.updated_by or current.created_by
        if not allow_self_approval and author and author == caller.get("object_id"):
            raise ApprovalError("Separation of duties: the author of a revision cannot approve it", status_code=403)

        now = datetime.now(timezone.utc).isoformat()
        existing.update({
            "approval_status": "approved",
            "approved_revision": current.revision,
            "approved_yaml": current.yaml,
            "approved_yaml_sha256": current.yaml_sha256,
            "approved_by": caller.get("object_id"),
            "approved_at": now,
            "updated_at": now,
        })
        updated = await self.update(existing)
        return Pipeline(**updated)

    # TODO: when pipeline deleted, delete also pipeline executions
    async def delete_pipeline_by_id(self, pipeline_id: str) -> bool:
        """Delete a pipeline instance by ID"""
        existing = await self.get_by_id(pipeline_id)
        if not existing:
            return False
        
        # check if pipeline is in use by any vault
        from app.dependencies import get_vault_service
        vault_service = await get_vault_service()
        
        in_use_vaults = await vault_service.check_pipeline_in_use_by_vault(pipeline_id=pipeline_id)
        if in_use_vaults:
            raise ValueError(f"Pipeline is in use by vaults: {in_use_vaults}")

        return await self.delete(pipeline_id)
        
    
    async def check_step_instance_in_use(self, step_instance_id: str) -> List[str]:
        """Check if a step instance is used in any pipeline"""
        # query = "SELECT * FROM c WHERE c.name=@name"
        # params = [{"name": "@name", "value": name}]
        # items = await self.query(query, params)
        
        pipelines = await self.list_pipelines()
        in_use_pipelines = []
        for pipeline in pipelines:
            steps = pipeline.get("steps", [])
            if step_instance_id in steps:
                in_use_pipelines.append(pipeline.get("name"))
        
        return in_use_pipelines