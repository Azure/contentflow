"""
Pipeline executor for managing pipeline execution and output capture.

This module provides the PipelineExecutor class that handles:
- Loading pipelines from configuration
- Executing pipelines with proper context
- Capturing pipeline outputs and events
- Managing pipeline lifecycle
"""

import logging
import traceback
import uuid
from typing import Any, Dict, List, Optional, AsyncIterator, Union, cast
from pathlib import Path
from datetime import datetime, timezone
from enum import Enum
from pydantic import BaseModel, Field

from agent_framework import Workflow, WorkflowRunResult, WorkflowEvent
import yaml

from ..models import Content
from .pipeline_factory import PipelineFactory
from ._pipeline import PipelineEvent, PipelineResult, PipelineStatus

logger = logging.getLogger("contentflow.lib.pipeline.executor")


async def cleanup_workflow_executors(workflow: Any) -> None:
    """Call ``cleanup()`` on every executor of an Agent Framework workflow (errors are logged, not raised)."""
    get_executors = getattr(workflow, "get_executors_list", None)
    for executor in (get_executors() if get_executors else []):
        cleanup = getattr(executor, "cleanup", None)
        if cleanup is None:
            continue
        try:
            result = cleanup()
            if hasattr(result, "__await__"):
                await result
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Cleanup of executor '{getattr(executor, 'id', '?')}' failed: {e}")

class PipelineExecutor:
    """
    Executor for running pipelines and capturing outputs.
    
    This class provides:
    - Loading pipelines from configuration files
    - Executing pipelines with document inputs
    - Capturing events and outputs
    - Managing pipeline lifecycle (initialization, execution, cleanup)
    - Result aggregation and reporting
    
    Example:
        ```python
        # Create executor from config
        executor = PipelineExecutor.from_config_file(
            config_path="pipeline_config.yaml",
            pipeline_name="document_processing"
        )
        
        # Initialize
        await executor.initialize()
        
        # Execute pipeline
        result = await executor.execute(document)
        
        # Check results
        print(f"Status: {result.status}")
        print(f"Duration: {result.duration_seconds}s")
        print(f"Events: {len(result.events)}")
        
        # Cleanup
        await executor.cleanup()
        ```
    
    Example (with context manager):
        ```python
        async with PipelineExecutor.from_config_file(
            config_path="pipeline_config.yaml",
            pipeline_name="document_processing"
        ) as executor:
            result = await executor.execute(document)
        ```
    """
    
    def __init__(
        self,
        factory: PipelineFactory,
        pipeline_name: str,
        pipeline: Optional[Workflow] = None,
        auto_initialize: bool = True,
        execution_id: Optional[str] = None,
    ):
        """
        Initialize the pipeline executor.
        
        Args:
            factory: PipelineFactory instance
            pipeline_name: Name of the pipeline to execute
            pipeline: Pre-created Workflow instance (optional, internal implementation detail)
            auto_initialize: Whether to auto-initialize on first execute
            execution_id: Value for ``${execution.id}`` placeholders that are still in the definition
                (the API and worker fill them before the library runs). Default: a new UUID per execute()
                call; ``${execution.pipeline_id}`` is filled with the pipeline name.
        """
        self.factory = factory
        self.pipeline_name = pipeline_name
        self._pipeline = pipeline
        self.auto_initialize = auto_initialize
        self._fixed_execution_id = execution_id
        self.execution_id = execution_id or str(uuid.uuid4())
        self._built_execution_id: Optional[str] = None
        self._runs = 0
        
        self._initialized = False
        self._events: List[PipelineEvent] = []
        
        logger.info(f"PipelineExecutor created for pipeline: {pipeline_name}")
    
    @classmethod
    def from_config_file(
        cls,
        config_path: Union[str, Path],
        pipeline_name: Optional[str] = None,
        executor_catalog_path: Optional[Union[str, Path]] = None,
        auto_initialize: bool = True,
        execution_id: Optional[str] = None,
    ) -> "PipelineExecutor":
        """
        Create a PipelineExecutor from configuration file.
        
        Args:
            config_path: Path to pipeline configuration YAML
            pipeline_name: Name of the pipeline to execute (default: the file's ``pipeline:``
                entry or its only pipeline)
            executor_catalog_path: Optional path to executor catalog
            auto_initialize: Whether to auto-initialize on first execute
            
        Returns:
            Configured PipelineExecutor instance
        """
        logger.info(f"Creating PipelineExecutor from config: {config_path}")
        
        # Create factory
        factory = PipelineFactory.from_config_file(
            pipeline_config_path=config_path,
            executor_catalog_path=executor_catalog_path
        )
        
        pipeline_name = pipeline_name or factory.main_pipeline_name
        if not pipeline_name:
            raise ValueError(
                f"{config_path} defines several pipelines; pass pipeline_name "
                f"(available: {factory.get_pipeline_names()})"
            )
        
        # Create executor
        return cls(
            factory=factory,
            pipeline_name=pipeline_name,
            auto_initialize=auto_initialize,
            execution_id=execution_id,
        )
        
    @classmethod
    def from_pipeline_definition_dict(
        cls,
        pipeline_definition: Dict[str, Any],
        executor_catalog_path: Optional[Union[str, Path]] = None,
        auto_initialize: bool = True,
        pipeline_name: Optional[str] = None,
        pipeline_resolver: Optional[Any] = None,
        execution_id: Optional[str] = None,
    ) -> "PipelineExecutor":
        """
        Create a PipelineExecutor from a pipeline definition dictionary or a parsed pipeline document.
        
        Pipeline definition dict format:
        ```python
        {
            "name": "document_processing",
            "executors": [
                {
                    "id": "retrieve_content",
                    "type": "content_retriever",
                    "settings": {
                        "container_name": "documents"
                    }
                },
                {
                    "id": "extract_content",
                    "type": "azure_document_intelligence_extractor"
                }
            ],
            "execution_sequence": ["retrieve_content", "extract_content"]
            # or
            "edges": [
                {"from": "retrieve_content", "to": "extract_content"}
            ],
            # optional sub-pipelines used by `subpipeline` steps
            "subpipelines": [ {"name": "per_document", "executors": [...], ...} ]
        }
        ```
        
        A whole parsed YAML document (``{"pipeline": {...}}`` and/or ``{"pipelines": [...]}``) is
        also accepted, so the other pipelines of the document can be used as sub-pipelines.
        
        Args:
            pipeline_definition: Dict with a pipeline definition, or a parsed pipeline document
            executor_catalog_path: Optional path to executor catalog
            auto_initialize: Whether to auto-initialize on first execute
            pipeline_name: Pipeline to run when the document defines several pipelines
                (default: the ``pipeline:`` entry, the only pipeline, or the only pipeline that is
                not used as a sub-pipeline)
            pipeline_resolver: Optional callable resolving saved-pipeline references
                (``settings.pipeline_id``) and sub-pipelines that are not defined in the document; it
                receives the sub-pipeline step settings and returns a definition named ``saved_<id>``
            execution_id: Value for unfilled ``${execution.id}`` placeholders (default: a UUID per run)
            
        Returns:
            Configured PipelineExecutor instance
        """
        logger.info(f"Creating PipelineExecutor from pipeline definition dict.")
        
        # Create factory
        factory = PipelineFactory.from_pipeline_definition_dict(
            pipeline_definition=pipeline_definition,
            executor_catalog_path=executor_catalog_path,
            pipeline_name=pipeline_name,
            pipeline_resolver=pipeline_resolver,
        )
        
        # Create executor
        return cls(
            factory=factory,
            pipeline_name=factory.main_pipeline_name,
            auto_initialize=auto_initialize,
            execution_id=execution_id,
        )
    
    @classmethod
    def from_pipeline_document(
        cls,
        document: Dict[str, Any],
        pipeline_name: Optional[str] = None,
        executor_catalog_path: Optional[Union[str, Path]] = None,
        auto_initialize: bool = True,
        pipeline_resolver: Optional[Any] = None,
        execution_id: Optional[str] = None,
    ) -> "PipelineExecutor":
        """
        Create a PipelineExecutor from a parsed pipeline YAML document (``pipeline:``/``pipelines:``).
        
        Every pipeline in the document is available to ``subpipeline`` steps. Use this entry point
        when the stored YAML may contain a ``pipelines:`` list.
        """
        return cls.from_pipeline_definition_dict(
            pipeline_definition=document,
            executor_catalog_path=executor_catalog_path,
            auto_initialize=auto_initialize,
            pipeline_name=pipeline_name,
            pipeline_resolver=pipeline_resolver,
            execution_id=execution_id,
        )
    
    @classmethod
    async def from_config_file_initialized(
        cls,
        config_path: Union[str, Path],
        pipeline_name: str,
        executor_catalog_path: Optional[Union[str, Path]] = None,
    ) -> "PipelineExecutor":
        """
        Create and initialize a PipelineExecutor from configuration file.
        
        Args:
            config_path: Path to pipeline configuration YAML
            pipeline_name: Name of the pipeline to execute
            executor_catalog_path: Optional path to executor catalog
            
        Returns:
            Initialized PipelineExecutor instance
        """
        pipeline_executor = cls.from_config_file(
            config_path=config_path,
            pipeline_name=pipeline_name,
            executor_catalog_path=executor_catalog_path,
            auto_initialize=False
        )
        
        await pipeline_executor.initialize()
        return pipeline_executor
    
    async def initialize(self) -> None:
        """
        Initialize the pipeline executor.
        
        This includes:
        - Initializing all connectors
        - Creating the pipeline instance
        """
        if self._initialized:
            logger.debug("PipelineExecutor already initialized")
            return
        
        logger.info(f"Initializing PipelineExecutor for: {self.pipeline_name}")
        
        # Create pipeline if not provided
        if self._pipeline is None:
            await self._build_pipeline()
        
        self._initialized = True
        logger.info("PipelineExecutor initialization complete")
    
    async def _build_pipeline(self) -> None:
        self.factory.execution_values = {"id": self.execution_id, "pipeline_id": self.pipeline_name}
        self._pipeline = await self.factory.create_pipeline(self.pipeline_name)
        self._built_execution_id = self.execution_id
        logger.debug(f"Pipeline created: {self.pipeline_name} (execution id {self.execution_id})")
    
    async def _prepare_run(self) -> None:
        """Give every run its own ``${execution.id}``; rebuild only when the definition uses the placeholder."""
        if self._runs > 0 and not self._fixed_execution_id:
            self.execution_id = str(uuid.uuid4())
        self._runs += 1
        if (self._built_execution_id is not None and self._built_execution_id != self.execution_id
                and self.factory.uses_execution_placeholders()):
            await self._build_pipeline()
    
    async def _cleanup_executors(self) -> None:
        """Let every executor release run resources (for example delete temporary files)."""
        if self._pipeline is None:
            return
        await cleanup_workflow_executors(self._pipeline)
    
    async def cleanup(self) -> None:
        """
        Cleanup the pipeline executor.
        
        This includes:
        - Releasing executor resources such as temporary files
        - Clearing cached data
        """
        logger.info("Cleaning up PipelineExecutor")
        
        await self._cleanup_executors()
        self._initialized = False
        logger.info("PipelineExecutor cleanup complete")
    
    async def execute(
        self,
        input: Union[Content, List[Content]],
        metadata: Optional[Dict[str, Any]] = None
    ) -> PipelineResult:
        """
        Execute the pipeline with a document.
        
        Args:
            input: Document or list of Documents to process
            metadata: Additional metadata to include in result
            
        Returns:
            PipelineResult with execution results
        """
        
        # Auto-initialize if needed
        if not self._initialized and self.auto_initialize:
            await self.initialize()

        if not self._initialized:
            raise RuntimeError(
                "PipelineExecutor not initialized. Call initialize() first or "
                "set auto_initialize=True"
            )
        
        await self._prepare_run()

        logger.info(
            f"Executing pipeline '{self.pipeline_name}' for input of {len(input) if isinstance(input, list) else 1} document(s)."
        )

        # Track execution
        start_time = datetime.now(timezone.utc)
        status = PipelineStatus.RUNNING
        error_msg = None
        events: List[PipelineEvent] = []
        result = None

        try:
            # Execute
            result = input
        
            workflow_run_result : WorkflowRunResult = await self._pipeline.run(input)
            logger.debug(f"Workflow Run Result obtained...")

            events = [PipelineEvent(
                event_type=event.type,
                executor_id=event.executor_id if hasattr(event, "executor_id") else (event.source_executor_id if hasattr(event, "source_executor_id") else None),
                data=event.data if hasattr(event, "data") else {},
                error=None
            ) for event in workflow_run_result]
            
            # get the data from the last output event
            workflow_output_events = [event for event in workflow_run_result if event.type == "output"]
            if len(workflow_output_events) > 0:
                last_output_event = workflow_output_events[-1]
                if last_output_event.data:
                    result = last_output_event.data
                    if isinstance(result, Content):
                        result = cast(Content, result)
                    elif isinstance(result, list):
                        result = cast(List[Content], result)
                    
                    logger.debug(f"Extracted result with {len(result) if isinstance(result, list) else 1} document(s) from last output event. ")
            
            status = PipelineStatus.COMPLETED
            logger.info(f"Pipeline execution completed: {self.pipeline_name}")
        except Exception as e:
            status = PipelineStatus.FAILED
            error_msg = str(e) or traceback.format_exc()
            logger.error(
                f"Pipeline execution failed: {self.pipeline_name}",
                exc_info=True
            )
        finally:
            await self._cleanup_executors()

        # Calculate duration
        end_time = datetime.now(timezone.utc)
        duration = (end_time - start_time).total_seconds()

        # Create result
        result = PipelineResult(
            pipeline_name=self.pipeline_name,
            status=status,
            content=result,
            events=events,
            start_time=start_time,
            end_time=end_time,
            duration_seconds=duration,
            error=error_msg,
            metadata=metadata or {}
        )

        logger.info(
            f"Pipeline execution result: status={status}, "
            f"duration={duration:.2f}s, events={len(events)}"
        )

        return result
    
    async def execute_stream(
        self,
        input: Union[Content, List[Content]],
    ) -> AsyncIterator[PipelineEvent]:
        """
        Execute pipeline and stream events as they occur.
        
        Args:
            input: Document or list of Documents to process
            
        Yields:
            PipelineEvent objects as they occur
        """
        # Auto-initialize if needed
        if not self._initialized and self.auto_initialize:
            await self.initialize()
        
        if not self._initialized:
            raise RuntimeError("PipelineExecutor not initialized")
        
        await self._prepare_run()
        
        logger.debug(f"Streaming pipeline execution: {self.pipeline_name}")
        
        try:
            async for event in self._pipeline.run(message=input, stream=True):
                # Create pipeline event
                pipeline_event = PipelineEvent(
                    event_type=event.type,
                    executor_id=event.executor_id if hasattr(event, "executor_id") else (event.source_executor_id if hasattr(event, "source_executor_id") else None),
                    data=event.data if hasattr(event, "data") else {}
                )
                
                # Special handling for status events
                if (event.type == "status"):
                    logger.debug(
                        f"Pipeline execution status update: {self.pipeline_name} - Status: {pipeline_event.data}"
                    )
                    _additional_info = pipeline_event.additional_info or {}
                    _additional_info["state"] = event.state
                    pipeline_event.additional_info = _additional_info
                
                # Special handling for failure events
                if (event.type == "failed" or event.type == "executor_failed"):
                    logger.error(
                        f"Pipeline execution failed during streaming: {self.pipeline_name} - Error: {pipeline_event.error}"
                    )
                    pipeline_event.error = event.details
                
                
                # Yield event
                yield pipeline_event

        except Exception as e:
            # Yield error event
            error_event = PipelineEvent(
                event_type="Error",
                error=str(e),
                data={"exception": type(e).__name__}
            )
            
            yield error_event
        finally:
            await self._cleanup_executors()
    
    def get_pipeline_info(self) -> Dict[str, Any]:
        """
        Get information about the pipeline.
        
        Returns:
            Dict with pipeline information
        """
        return {
            "pipeline_name": self.pipeline_name,
            "initialized": self._initialized,
            "cached_events": len(self._events),
            "factory_info": {
                "pipelines": self.factory.get_pipeline_names(),
            }
        }
    
    async def __aenter__(self) -> "PipelineExecutor":
        """Async context manager entry."""
        await self.initialize()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Async context manager exit."""
        await self.cleanup()
