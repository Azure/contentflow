"""
Batch processing executors.

This module provides executors that process batches of documents or data
with various processing strategies.
"""

import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Union
from datetime import datetime

from agent_framework import WorkflowContext

from .base import BaseExecutor
from ..models import Content, ContentIdentifier, ExecutorLogEntry
    
logger = logging.getLogger("contentflow.executors.parallel_executor")


class ParallelExecutor(BaseExecutor, ABC):
    """
    Process multiple content items in parallel.
    
    Takes a content item or list of content items and processes
    them in parallel with controlled concurrency.
    
    For sub-workflow execution per content item, use SubWorkflowExecutor instead.
    
    Configuration (settings dict):
        - max_concurrent (int): Maximum concurrent document processing
          Default: 5
        - timeout_secs (int): Timeout per document in seconds
          Default: 300
        - continue_on_error (bool): Continue if a document fails
          Default: True
    
    Example:
        ```yaml
        - id: parallel_proc
          type: parallel_processor
          settings:
            max_concurrent: 10
            timeout_secs: 60
            continue_on_error: true
        ```
    """
    
    def __init__(
        self,
        id: str,
        settings: Optional[Dict[str, Any]] = None,
        **kwargs
    ):
        super().__init__(
            id=id,
            settings=settings,
            **kwargs
        )
        
        self.max_concurrent = self.get_setting("max_concurrent", default=5)
        self.timeout_secs = self.get_setting("timeout_secs", default=300)
        self.continue_on_error = self.get_setting("continue_on_error", default=True)
        
        if self.debug_mode:
            logger.debug(
                f"Initialized ParallelExecutor {self.id} with settings: "
                f"max_concurrent={self.max_concurrent}, "
                f"timeout_secs={self.timeout_secs}, "
                f"continue_on_error={self.continue_on_error}"
            )
    
    async def process_input(
        self,
        input: Union[Content, List[Content]],
        ctx: WorkflowContext[Union[Content, List[Content]], Union[Content, List[Content]]]
    ) -> Union[Content, List[Content]]:
        """
        Process content items in parallel.
        
        Error handling per item:
        - Each failed item keeps its data and gets a ``failed`` log entry with the error.
        - ``continue_on_error: true`` keeps processing the other items after a failure;
          ``false`` stops starting new items (items not started get a ``failed`` log entry).
        - After the batch, the executor raises the first error when ``fail_pipeline_on_error``
          is true (the run fails) or when ``continue_on_error`` is false (the original input then
          passes through as a non-fatal executor failure). Otherwise the batch is returned with the
          failed items marked.
        
        Args:
            input: Content item or list of content items to process
            ctx: Workflow context
            
        Returns:
            Content item or list of content items with processed content
        """
        items = input if isinstance(input, list) else [input]
        results: List[Optional[Content]] = [None] * len(items)
        errors: List[BaseException] = []
        stopped = False
        
        async def run(index: int, doc: Content) -> None:
            nonlocal stopped
            if stopped:
                self._log_item(doc, datetime.now(), "failed", [
                    "Not processed: an earlier item failed and continue_on_error is false"
                ])
                results[index] = doc
                return
            result, error = await self._process_content_item_internal(doc)
            results[index] = result
            if error is not None:
                errors.append(error)
                if not self.continue_on_error:
                    stopped = True
        
        if self.max_concurrent <= 1 or len(items) == 1:
            for index, doc in enumerate(items):
                await run(index, doc)
        else:
            semaphore = asyncio.Semaphore(self.max_concurrent)
            
            async def run_with_semaphore(index: int, doc: Content) -> None:
                async with semaphore:
                    await run(index, doc)
            
            await asyncio.gather(*(run_with_semaphore(i, doc) for i, doc in enumerate(items)))
        
        if errors:
            logger.warning(
                f"{self.id}: {len(errors)} of {len(items)} content item(s) failed "
                f"(continue_on_error={self.continue_on_error}, fail_pipeline_on_error={self.fail_pipeline_on_error})"
            )
            if self.fail_pipeline_on_error or not self.continue_on_error:
                raise errors[0]
        
        return results if isinstance(input, list) else results[0]
    
    def _log_item(self, content: Content, start_time: datetime, status: str, errors: List[str]) -> None:
        content.executor_logs.append(ExecutorLogEntry(
            executor_id=self.id,
            start_time=start_time,
            end_time=datetime.now(),
            status=status,
            details={},
            errors=errors
        ))
    
    async def _process_content_item_internal(
        self,
        content: Content
    ) -> tuple:
        """
        Wraps the method process_content_item and adds timeout and error handling.
        
        Returns:
            ``(content, None)`` on success or ``(original content, exception)`` on failure; the
            item gets a ``completed`` or ``failed`` log entry.
        """
        start_time = datetime.now()
        
        try:
            result = await asyncio.wait_for(
                self.process_content_item(content),
                timeout=self.timeout_secs
            )
            self._log_item(result, start_time, "completed", [])
            return result, None
            
        except Exception as e:
            if isinstance(e, asyncio.TimeoutError) and not str(e):
                e = asyncio.TimeoutError(f"{self.id}: processing timed out after {self.timeout_secs}s")
            logger.error(
                f"Content item failed in executor {self.id}: "
                f"{content.id.canonical_id if content.id else 'unknown'}: {str(e)}",
                exc_info=True
            )
            self._log_item(content, start_time, "failed", [str(e)])
            return content, e
        
    @abstractmethod
    async def process_content_item(
        self,
        content: Content
    ) -> Content:
        """
        Process a single content item.
        
        Override this method to implement custom content processing logic.
        
        Args:
            content: Content item to process
            
        Returns:
            Processed content item
        """
        # Subclasses should override with actual processing
        raise NotImplementedError("Subclasses must implement process_content_item method.")