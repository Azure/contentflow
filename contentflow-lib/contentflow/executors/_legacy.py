"""
Compatibility layer for the legacy batch/sub-workflow executors (``batch_*.py``, ``parallel.py``,
``subworkflow.py``) that were written against the former doc-proc-lib ``Document`` model.

These modules are not registered in the executor catalog. They import cleanly so they can be read,
tested or ported; new pipelines should use the catalog executors (``for_each_content``,
``subpipeline``, ``table_row_splitter``, ``fan_in_aggregator``, ...).
"""

from abc import abstractmethod
from typing import Any, Dict, List, Optional, Union

from agent_framework import WorkflowContext

from .base import BaseExecutor
from ..models import Content, ContentIdentifier


class Document(Content):
    """The legacy Document model mapped onto Content; a string ``id`` becomes a ContentIdentifier."""
    
    def __init__(self, id: Any = None, **data: Any):
        if isinstance(id, str):
            id = ContentIdentifier(canonical_id=id, unique_id=id)
        super().__init__(id=id, **data)


class DocumentExecutor(BaseExecutor):
    """Legacy executor base: ``process_document(document, ctx)`` is called once per content item."""
    
    def __init__(self, id: Optional[str] = None, settings: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(id=id or self.__class__.__name__, settings=settings, **kwargs)
    
    async def process_input(
        self,
        input: Union[Content, List[Content]],
        ctx: WorkflowContext
    ) -> Union[Content, List[Content]]:
        if not isinstance(input, list):
            return await self.process_document(input, ctx)
        results: List[Content] = []
        for document in input:
            result = await self.process_document(document, ctx)
            results.extend(result if isinstance(result, list) else [result])
        return results
    
    @abstractmethod
    async def process_document(self, document: Content, ctx: WorkflowContext) -> Union[Content, List[Content]]:
        """Process one content item."""
        raise NotImplementedError
