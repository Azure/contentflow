"""Sub-pipeline executor: runs a nested pipeline as one step of the current pipeline."""

import inspect
import logging
from typing import Any, Awaitable, Callable, Dict, List, Optional, Union

from agent_framework import WorkflowContext

from .base import BaseExecutor
from ..models import Content

logger = logging.getLogger("contentflow.executors.subpipeline")

# Async (or sync) callable that returns a freshly built Agent Framework workflow for the nested pipeline.
WorkflowBuilderCallable = Callable[[], Union[Any, Awaitable[Any]]]


class SubPipelineExecutor(BaseExecutor):
    """
    Run a nested pipeline once per incoming batch and forward only its final output.
    
    The nested pipeline is referenced by name (a pipeline defined in the same document, under
    ``subpipelines:`` of the current pipeline, or in the ``pipelines:`` list of a pipeline file) or
    defined inline as a mapping with ``executors`` and ``execution_sequence``/``edges``.
    
    Only the outputs of the nested pipeline's terminal executors are returned, so the step after
    the sub-pipeline runs once per batch (not once per nested step). When the nested pipeline has
    several terminal executors their outputs are concatenated.
    
    Configuration (settings dict):
        - pipeline (str | dict): Name of the nested pipeline, or an inline pipeline definition.
          Required.
        - max_iterations (int): Superstep limit of the nested pipeline. Default: 100
        - allow_direct_output (bool): Emit the nested pipeline's result as pipeline output only and
          do not send it to the next executor. Default: False
        
        Also settings from BaseExecutor apply.
    """
    
    def __init__(
        self,
        id: str,
        settings: Optional[Dict[str, Any]] = None,
        workflow_builder: Optional[WorkflowBuilderCallable] = None,
        **kwargs
    ):
        super().__init__(id=id, settings=settings, **kwargs)
        
        self.pipeline_reference = self.settings.get("pipeline")
        if isinstance(self.pipeline_reference, str):
            self.pipeline_reference = self.pipeline_reference.strip()
        if not self.pipeline_reference:
            raise ValueError(f"{self.id}: setting 'pipeline' (sub-pipeline name or inline definition) is required")
        self.max_iterations = int(self.get_setting("max_iterations", default=100) or 100)
        self.allow_direct_output = bool(self.get_setting("allow_direct_output", default=False))
        self._workflow_builder = workflow_builder
        self._workflows: List[Any] = []
    
    async def _build_workflow(self):
        if self._workflow_builder is None:
            if not isinstance(self.pipeline_reference, dict):
                raise ValueError(
                    f"{self.id}: sub-pipeline '{self.pipeline_reference}' can only be resolved by the pipeline "
                    f"factory; define it inline (settings.pipeline as a mapping) when used outside a pipeline"
                )
            from ..pipeline.pipeline_factory import PipelineFactory
            factory = PipelineFactory.from_pipeline_definition_dict(
                {"name": f"{self.id}.inline", **self.pipeline_reference}
            )
            self._workflow_builder = lambda: factory.create_subpipeline_workflow(
                f"{self.id}.inline", max_iterations=self.max_iterations
            )
        workflow = self._workflow_builder()
        if inspect.isawaitable(workflow):
            workflow = await workflow
        return workflow
    
    async def process_input(
        self,
        input: Union[Content, List[Content]],
        ctx: WorkflowContext[Union[Content, List[Content]], Union[Content, List[Content]]]
    ) -> Union[Content, List[Content]]:
        workflow = await self._build_workflow()
        # Nested executors are cleaned up when the parent run ends (their temp files may be used downstream)
        self._workflows.append(workflow)
        result = await workflow.run(input)
        
        failures = [event for event in result if getattr(event, "type", None) in ("failed", "executor_failed")]
        if failures:
            details = getattr(failures[-1], "details", None) or getattr(failures[-1], "data", None)
            raise RuntimeError(f"{self.id}: sub-pipeline failed: {details}")
        
        outputs = [output for output in result.get_outputs() if output is not None]
        if not outputs:
            logger.warning(f"{self.id}: sub-pipeline produced no output; passing the input through")
            return input
        if len(outputs) == 1:
            return outputs[0]
        
        merged: List[Content] = []
        seen = set()
        for output in outputs:
            for item in (output if isinstance(output, list) else [output]):
                if isinstance(item, Content) and id(item) not in seen:
                    seen.add(id(item))
                    merged.append(item)
        return merged
    
    async def _send_downstream(self, content, ctx) -> None:
        if self.allow_direct_output:
            return
        await super()._send_downstream(content, ctx)
    
    async def cleanup(self) -> None:
        from ..pipeline._pipeline_executor import cleanup_workflow_executors
        while self._workflows:
            await cleanup_workflow_executors(self._workflows.pop())
