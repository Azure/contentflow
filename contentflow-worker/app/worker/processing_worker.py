"""
Content processing worker for executing pipeline tasks.

This module implements the ContentProcessingWorker that:
- Receives a bounded number of content processing tasks from the queue and keeps them invisible
  to other workers (visibility heartbeat) while they are held
- Runs the pipeline revision that may run (see app.pipeline_definition) on each batch, bounded by
  TASK_TIMEOUT_SECONDS, with saved sub-pipelines resolved under the same governance before the run
- Retries unexpected errors up to MAX_TASK_RETRIES times (counted with the queue dequeue count),
  then marks the vault execution failed and dead-letters the message
- Reports execution status back to Cosmos DB
"""

import asyncio
import logging
import os
import signal
import socket
import threading
import time
import traceback
from datetime import datetime, timezone
from typing import Any, AsyncContextManager, Callable, Dict, List, Optional

from azure.identity import ChainedTokenCredential
from azure.cosmos import CosmosClient
from azure.cosmos import exceptions as cosmos_exceptions
from pydantic import ValidationError

from contentflow.pipeline import PipelineExecutor
from contentflow.models import Content
from contentflow.pipeline import PipelineResult
from contentflow.utils import get_azure_credential, make_safe_json, redact_text

from app.models import ContentProcessingTask, TaskType
from app.pipeline_definition import (
    PipelineNotRunnableError,
    apply_execution_values,
    build_run_document,
    exclude_executor,
    get_pipeline_definition,
    make_pipeline_resolver,
    resolve_subpipelines,
    select_runnable_definition,
)
from app.queue_client import TaskQueueClient
from app.settings import WorkerSettings

logger = logging.getLogger("contentflow.worker.processing_worker")

TERMINAL_STATUSES = {"completed", "failed", "skipped"}
RETRY_BASE_DELAY_SECONDS = 30
MAX_ERROR_LENGTH = 4000
OUTPUT_TOO_LARGE_NOTE = {"data": "Output data too large to store in Cosmos DB. View output saved by output executor(s)."}

PipelineResolver = Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]
PipelineFactory = Callable[[Dict[str, Any], Dict[str, Any], PipelineResolver], AsyncContextManager[Any]]


def _default_pipeline_factory(definition: Dict[str, Any], document: Dict[str, Any],
                              pipeline_resolver: PipelineResolver) -> AsyncContextManager[Any]:
    """Create the pipeline executor from the whole document, so the document's other pipelines are
    available to ``subpipeline`` steps, and saved pipelines (``settings.pipeline_id``) come from the resolver."""
    from_document = getattr(PipelineExecutor, "from_pipeline_document", None)
    if from_document is not None:
        return from_document(document, pipeline_name=definition.get("name"), pipeline_resolver=pipeline_resolver)
    return PipelineExecutor.from_pipeline_definition_dict(pipeline_definition=definition)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _truncate(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    text = redact_text(str(text))
    return text if len(text) <= MAX_ERROR_LENGTH else text[:MAX_ERROR_LENGTH] + "… (truncated)"


class TaskTimeoutError(Exception):
    """The pipeline did not finish within TASK_TIMEOUT_SECONDS."""


class _ReleasedOnShutdown(Exception):
    """The worker is stopping and released the in-flight batch back to the queue."""


class _HeldMessage:
    """A received queue message that this process keeps invisible until it is deleted or released."""

    def __init__(self, message):
        self.message = message
        self.renewed_at = time.monotonic()
        self.done = False
        self.lost = False


class _PipelineThread(threading.Thread):
    """Runs one pipeline coroutine on its own event loop so the caller can enforce a timeout,
    keep renewing message visibility and cancel the run."""

    def __init__(self, coro_factory: Callable[[], Any], name: str):
        super().__init__(name=name, daemon=True)
        self._coro_factory = coro_factory
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._task: Optional[asyncio.Task] = None
        self._cancel_requested = False
        self.result: Any = None
        self.error: Optional[BaseException] = None

    def run(self):
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            with self._lock:
                self._loop = loop
                self._task = loop.create_task(self._coro_factory())
                if self._cancel_requested:
                    self._task.cancel()
            self.result = loop.run_until_complete(self._task)
        except BaseException as e:  # includes CancelledError
            self.error = e
        finally:
            with self._lock:
                self._loop = None
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
                if self.error is None:
                    loop.run_until_complete(loop.shutdown_default_executor())
            except BaseException:
                pass
            loop.close()

    def cancel(self):
        with self._lock:
            self._cancel_requested = True
            if self._loop is not None and self._task is not None:
                try:
                    self._loop.call_soon_threadsafe(self._task.cancel)
                except RuntimeError:
                    pass


class ContentProcessingWorker:
    """
    Worker process for executing content processing tasks.
    
    This worker:
    1. Receives up to QUEUE_MAX_MESSAGES ContentProcessingTask messages and renews their visibility
       while it holds them
    2. Loads the pipeline revision that may run from Cosmos DB
    3. Executes the pipeline on the content within TASK_TIMEOUT_SECONDS
    4. Updates execution status in Cosmos DB
    5. Deletes the message once the execution reaches a final state, retries unexpected errors with
       a back-off, and dead-letters messages that exhausted their attempts
    """
    
    def __init__(
        self,
        worker_id: int,
        settings: WorkerSettings,
        stop_event,
        pipeline_factory: Optional[PipelineFactory] = None,
    ):
        """
        Initialize the content processing worker.
        
        Args:
            worker_id: Unique worker identifier
            settings: Worker configuration settings
            stop_event: Multiprocessing event for graceful shutdown
            pipeline_factory: Creates the pipeline executor (async context manager) for a definition
        """
        self.worker_id = worker_id
        self.settings = settings
        self.stop_event = stop_event
        self.name = f"ContentProcessingWorker-{worker_id}"
        self.identity = f"{self.name}@{socket.gethostname()}"
        self.pipeline_factory: PipelineFactory = pipeline_factory or _default_pipeline_factory
        
        # Time a cancelled pipeline gets to stop before the process restarts itself
        self.cancel_grace_seconds: float = 10.0
        self._exit_process: Callable[[int], None] = os._exit
        self._restart_required = False
        self._held: List[_HeldMessage] = []
        
        # Azure clients (initialized in run)
        self.credential: Optional[ChainedTokenCredential] = None
        self.queue_client: Optional[TaskQueueClient] = None
        self.cosmos_client: Optional[CosmosClient] = None
        
        logger.info(f"Initialized {self.name}")
    
    @property
    def receive_batch_size(self) -> int:
        return max(1, min(32, int(self.settings.QUEUE_MAX_MESSAGES)))
    
    @property
    def visibility_timeout(self) -> int:
        return max(1, int(self.settings.QUEUE_VISIBILITY_TIMEOUT_SECONDS))
    
    @property
    def renew_interval(self) -> float:
        return max(1.0, self.visibility_timeout / 3)
    
    @property
    def max_attempts(self) -> int:
        return 1 + max(0, int(self.settings.MAX_TASK_RETRIES))
    
    def run(self):
        """Main worker loop"""
        logger.info(f"{self.name} starting...")
        
        # Setup signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        
        try:
            # Initialize Azure clients
            self._initialize_clients()
            
            # Main processing loop
            logger.info(f"{self.name} entering main processing loop")
            
            while not self.stop_event.is_set():
                try:
                    received = self._process_batch()
                    
                    # Poll again immediately while there is work; back off when the queue is empty
                    if not received and not self.stop_event.is_set():
                        self.stop_event.wait(self.settings.QUEUE_POLL_INTERVAL_SECONDS)
                        
                except Exception as e:
                    logger.error(f"{self.name} error in processing loop: {e}")
                    logger.error(traceback.format_exc())
                    self.stop_event.wait(5)  # Back off on error
                    
        except KeyboardInterrupt:
            logger.info(f"{self.name} received interrupt signal")
        except Exception as e:
            logger.error(f"{self.name} fatal error: {e}")
            logger.error(traceback.format_exc())
        finally:
            logger.info(f"{self.name} shutting down...")
    
    def _initialize_clients(self):
        """Initialize Azure clients"""
        logger.info(f"{self.name} initializing Azure clients...")
        
        # Initialize credential
        self.credential = get_azure_credential()
        
        # Initialize queue client
        self.queue_client = TaskQueueClient(
            queue_url=self.settings.STORAGE_ACCOUNT_WORKER_QUEUE_URL,
            queue_name=self.settings.STORAGE_WORKER_QUEUE_NAME,
            credential=self.credential
        )
        
        # Initialize Cosmos DB client
        self.cosmos_client = CosmosClient(
            url=self.settings.COSMOS_DB_ENDPOINT,
            credential=self.credential
        )
        
        logger.info(f"{self.name} clients initialized")
    
    # region queue handling
    
    def _process_batch(self) -> int:
        """Receive and process a bounded batch of messages. Returns the number of messages received."""
        logger.debug(f"{self.name} polling for up to {self.receive_batch_size} message(s)")
        try:
            messages = self.queue_client.receive_messages(
                max_messages=self.receive_batch_size,
                visibility_timeout=self.visibility_timeout
            )
        except Exception as e:
            logger.error(f"{self.name} error receiving messages: {e}")
            logger.error(traceback.format_exc())
            return 0
        
        if not messages:
            logger.debug(f"{self.name} no messages in queue")
            return 0
        
        logger.debug(f"{self.name} received {len(messages)} message(s)")
        self._held = [_HeldMessage(m) for m in messages]
        try:
            for held in list(self._held):
                if self.stop_event.is_set() or self._restart_required:
                    break
                self._renew_held_messages()
                try:
                    self._process_message(held)
                except Exception as e:
                    # The message becomes visible again when its visibility timeout expires
                    logger.error(f"{self.name} failed to process message {held.message.id}: {e}")
                    logger.error(traceback.format_exc())
                finally:
                    held.done = True
        finally:
            # Hand messages this process did not get to back to other workers immediately
            for held in self._held:
                if not held.done:
                    self._release(held, 0)
            self._held = []
        
        if self._restart_required:
            logger.error(
                f"{self.name} a timed-out pipeline did not stop after cancellation; "
                "restarting the worker process to reclaim its resources"
            )
            self._exit_process(70)
        return len(messages)
    
    def _renew_held_messages(self, force: bool = False):
        """Extend the visibility of every message this process holds (visibility heartbeat)."""
        now = time.monotonic()
        for held in self._held:
            if held.done or held.lost:
                continue
            if not force and now - held.renewed_at < self.renew_interval:
                continue
            try:
                updated = self.queue_client.update_message_visibility(held.message, self.visibility_timeout)
                if updated is not None and getattr(updated, "pop_receipt", None):
                    held.message.pop_receipt = updated.pop_receipt
                held.renewed_at = now
            except Exception as e:
                held.lost = True
                logger.warning(
                    f"{self.name} could not extend visibility of message {held.message.id}; "
                    f"another worker may receive it: {e}"
                )
    
    def _release(self, held: _HeldMessage, delay_seconds: int):
        """Make a held message visible again after ``delay_seconds``."""
        held.done = True
        try:
            updated = self.queue_client.update_message_visibility(held.message, max(0, int(delay_seconds)))
            if updated is not None and getattr(updated, "pop_receipt", None):
                held.message.pop_receipt = updated.pop_receipt
        except Exception as e:
            logger.warning(f"{self.name} could not release message {held.message.id}: {e}")
    
    def _delete(self, held: _HeldMessage):
        held.done = True
        try:
            self.queue_client.delete_message(held.message)
        except Exception as e:
            logger.warning(f"{self.name} could not delete message {held.message.id}: {e}")
    
    def _dead_letter(self, held: _HeldMessage, reason: str):
        held.done = True
        try:
            self.queue_client.dead_letter_message(held.message, reason)
        except Exception as e:
            logger.error(f"{self.name} could not dead-letter message {held.message.id}: {e}")
    
    def _attempt_number(self, message, execution: Dict[str, Any]) -> int:
        """Attempt number from the queue dequeue count, not counting releases on worker shutdown."""
        dequeue_count = int(getattr(message, "dequeue_count", None) or 1)
        releases = int(execution.get("shutdown_releases") or 0)
        return max(1, dequeue_count - releases)
    
    def _retry_delay(self, attempt: int) -> int:
        return min(self.visibility_timeout, RETRY_BASE_DELAY_SECONDS * (2 ** max(0, attempt - 1)))
    
    # endregion
    
    def _process_message(self, held: _HeldMessage):
        """Process a single message"""
        message = held.message
        logger.debug(f"{self.name} processing message {message.id}")
        
        try:
            task_type, payload = self.queue_client.parse_message(message)
        except Exception as e:
            self._dead_letter(held, f"message cannot be parsed: {e}")
            return
        
        if task_type != TaskType.CONTENT_PROCESSING:
            self._dead_letter(held, f"unsupported task type '{task_type}'")
            return
        
        try:
            task = ContentProcessingTask(**payload)
        except ValidationError as e:
            self._dead_letter(held, f"invalid content processing task: {e}")
            return
        
        execution = self._read_execution(task.execution_id)
        if execution is None:
            # Records are deleted together with their vault
            logger.warning(
                f"{self.name} vault execution {task.execution_id} no longer exists (vault deleted?); "
                f"dropping message {message.id}"
            )
            self._delete(held)
            return
        
        if execution.get("status") in TERMINAL_STATUSES:
            logger.info(
                f"{self.name} vault execution {task.execution_id} is already {execution.get('status')}; "
                f"deleting duplicate message {message.id}"
            )
            self._delete(held)
            return
        
        attempt = self._attempt_number(message, execution)
        if attempt > self.max_attempts:
            last_error = execution.get("last_error") or "the worker stopped while processing the batch"
            error = f"Abandoned after {self.max_attempts} attempt(s). Last error: {last_error}"
            self._update_execution(task.execution_id,
                                   status="failed",
                                   status_message=f"Failed after {self.max_attempts} attempt(s). View the error for details.",
                                   error=_truncate(error),
                                   completed_at=_now())
            self._dead_letter(held, error)
            return
        
        try:
            self._execute_task(task, attempt, held)
        except _ReleasedOnShutdown:
            self._update_execution(task.execution_id,
                                   status="pending",
                                   status_message="Released on worker shutdown; the batch will be processed again.",
                                   shutdown_releases=int(execution.get("shutdown_releases") or 0) + 1)
            self._release(held, 0)
            return
        except Exception as e:
            error = _truncate(f"{type(e).__name__}: {e}")
            logger.error(f"{self.name} attempt {attempt}/{self.max_attempts} of task {task.task_id} failed: {error}")
            logger.debug(traceback.format_exc())
            if attempt >= self.max_attempts:
                self._update_execution(task.execution_id,
                                       status="failed",
                                       status_message=f"Failed after {attempt} attempt(s). View the error for details.",
                                       error=error,
                                       last_error=error,
                                       completed_at=_now())
                self._dead_letter(held, error)
            else:
                delay = self._retry_delay(attempt)
                self._update_execution(task.execution_id,
                                       status="pending",
                                       status_message=f"Attempt {attempt} of {self.max_attempts} failed; retrying in {delay} s.",
                                       last_error=error)
                self._release(held, delay)
            return
        
        self._delete(held)
        logger.debug(f"{self.name} completed message {message.id}")
    
    def _execute_task(self, task: ContentProcessingTask, attempt: int, held: _HeldMessage):
        """
        Execute a content processing task and record its final state.
        
        Returns normally when the execution reached a final state (completed, failed or skipped) and
        the message can be deleted. Raises for errors that should be retried.
        """
        logger.debug(f"{self.name} executing task '{task.task_id}', with execution id '{task.execution_id}' for pipeline '{task.pipeline_name}'")
        
        pipeline = self._get_pipeline(task.pipeline_id)
        if pipeline is None:
            self._update_execution(task.execution_id,
                                   status="failed",
                                   status_message="Pipeline not found. View the error for details.",
                                   error=f"Pipeline '{task.pipeline_id}' not found",
                                   completed_at=_now())
            return
        
        try:
            runnable = select_runnable_definition(pipeline, self.settings.PIPELINE_APPROVAL_REQUIRED)
            definition = runnable.definition
            if task.executed_input_executor:
                definition = exclude_executor(definition, task.executed_input_executor)
            run_document = build_run_document(runnable, definition)
            # Saved pipelines referenced by sub-pipeline steps are resolved (and checked) before the run
            subpipelines = resolve_subpipelines(run_document, self._get_pipeline,
                                                self.settings.PIPELINE_APPROVAL_REQUIRED,
                                                task.execution_id, task.pipeline_id)
            document = apply_execution_values(run_document, task.execution_id, task.pipeline_id)
            definition = get_pipeline_definition(document, runnable.pipeline_name)
        except PipelineNotRunnableError as e:
            logger.warning(f"{self.name} skipping task {task.task_id}: {e.message}")
            self._update_execution(task.execution_id,
                                   status="skipped",
                                   status_message=f"Skipped: {e.message}",
                                   error=e.message,
                                   skip_reason=e.reason,
                                   completed_at=_now())
            return
        
        if not task.content:
            self._update_execution(task.execution_id,
                                   status="failed",
                                   status_message="No input content. View the error for details.",
                                   error="No input content",
                                   completed_at=_now())
            return
        
        self._update_execution(task.execution_id,
                               status="running",
                               status_message=f"Running attempt {attempt} of {self.max_attempts} "
                                              f"with pipeline revision {runnable.revision}",
                               started_at=_now(),
                               attempts=attempt,
                               pipeline_revision=runnable.revision,
                               subpipeline_revisions={pid: sub.revision for pid, sub in subpipelines.items()})
        
        try:
            result = self._run_pipeline(definition, document, task.content, task, make_pipeline_resolver(subpipelines))
        except TaskTimeoutError as e:
            self._update_execution(task.execution_id,
                                   status="failed",
                                   status_message="Timed out. View the error for details.",
                                   error=str(e),
                                   completed_at=_now())
            return
        
        status = getattr(result.status, "value", result.status)
        if status == "completed":
            self._finish_with_result(task.execution_id, result,
                                     self._get_vault_should_save_output(task.vault_id),
                                     status="completed",
                                     status_message=f"Processed {self._count(result.content)} item(s) with pipeline "
                                                    f"revision {runnable.revision}",
                                     error=None,
                                     completed_at=_now())
            logger.debug(f"{self.name} task {task.task_id} completed successfully")
        else:
            error = result.error or f"Pipeline execution ended with status '{status}'"
            logger.error(f"{self.name} task {task.task_id} failed during execution: {error}")
            self._finish_with_result(task.execution_id, result, False,
                                     status="failed",
                                     status_message="Pipeline failed. View the error for details.",
                                     error=_truncate(error),
                                     completed_at=_now())
    
    def _run_pipeline(self, definition: Dict[str, Any], document: Dict[str, Any], content: List[Content],
                      task: ContentProcessingTask, pipeline_resolver: PipelineResolver) -> PipelineResult:
        """
        Run the pipeline on its own thread, renewing message visibility while it runs.
        
        Raises:
            TaskTimeoutError: the run exceeded TASK_TIMEOUT_SECONDS (it is cancelled)
            _ReleasedOnShutdown: the worker is stopping and the run did not finish within SHUTDOWN_GRACE_SECONDS
        """
        async def execute():
            async with self.pipeline_factory(definition, document, pipeline_resolver) as pipeline_executor:
                return await pipeline_executor.execute(content)
        
        timeout = max(1, int(self.settings.TASK_TIMEOUT_SECONDS))
        thread = _PipelineThread(execute, name=f"{self.name}-pipeline-{task.execution_id}")
        thread.start()
        
        deadline = time.monotonic() + timeout
        shutdown_deadline: Optional[float] = None
        while thread.is_alive():
            now = time.monotonic()
            if shutdown_deadline is None and self.stop_event.is_set():
                shutdown_deadline = now + max(0, int(self.settings.SHUTDOWN_GRACE_SECONDS))
                logger.info(f"{self.name} stopping; waiting up to {self.settings.SHUTDOWN_GRACE_SECONDS}s for {task.execution_id}")
            limit = min(deadline, shutdown_deadline) if shutdown_deadline is not None else deadline
            if now >= limit:
                break
            thread.join(timeout=min(limit - now, self.renew_interval, 1.0))
            self._renew_held_messages()
        
        if not thread.is_alive():
            if thread.error is not None:
                raise thread.error
            logger.debug(f"{self.name} pipeline execution result: {thread.result.status}")
            return thread.result
        
        timed_out = time.monotonic() >= deadline
        thread.cancel()
        thread.join(timeout=self.cancel_grace_seconds)
        if thread.is_alive():
            self._restart_required = True
        if not timed_out:
            raise _ReleasedOnShutdown()
        raise TaskTimeoutError(f"Pipeline did not finish within TASK_TIMEOUT_SECONDS ({timeout} s) and was cancelled")
    
    @staticmethod
    def _count(content: Any) -> int:
        if content is None:
            return 0
        return len(content) if isinstance(content, list) else 1
    
    # region Cosmos DB
    
    def _container(self, name: str):
        database = self.cosmos_client.get_database_client(self.settings.COSMOS_DB_NAME)
        return database.get_container_client(name)
    
    def _get_pipeline(self, pipeline_id: str) -> Optional[dict]:
        """Get the pipeline document, or None if it doesn't exist (other errors propagate and are retried)."""
        try:
            return self._container(self.settings.COSMOS_DB_CONTAINER_PIPELINES).read_item(item=pipeline_id, partition_key=pipeline_id)
        except cosmos_exceptions.CosmosResourceNotFoundError:
            logger.error(f"{self.name} pipeline not found: {pipeline_id}")
            return None
    
    def _read_execution(self, execution_id: str) -> Optional[dict]:
        try:
            return self._container(self.settings.COSMOS_DB_CONTAINER_VAULT_EXECUTIONS).read_item(item=execution_id, partition_key=execution_id)
        except cosmos_exceptions.CosmosResourceNotFoundError:
            return None
    
    def _update_execution(self, execution_id: str, **fields):
        """Apply ``fields`` to a vault execution record."""
        container = self._container(self.settings.COSMOS_DB_CONTAINER_VAULT_EXECUTIONS)
        execution = container.read_item(item=execution_id, partition_key=execution_id)
        execution.update(fields)
        execution["processing_worker_id"] = self.identity
        execution["updated_at"] = _now()
        container.upsert_item(execution)
        logger.debug(f"{self.name} updated execution {execution_id}: status={execution.get('status')}")
    
    def _finish_with_result(self, execution_id: str, result: PipelineResult, should_save_output: bool, **fields):
        """Record the final state together with the output (full output or identifiers only) in one write."""
        items = result.content if isinstance(result.content, list) else ([result.content] if result.content is not None else [])
        
        def output_fields() -> Dict[str, Any]:
            if not items:
                return {}
            if should_save_output:
                content = [make_safe_json(c) for c in items]
            else:
                content = [c.id.model_dump() for c in items]
            return {"content": content, "number_of_items": len(items)}
        
        try:
            self._update_execution(execution_id, **fields, **output_fields())
        except cosmos_exceptions.CosmosHttpResponseError as ce:
            if ce.status_code != 413:
                raise
            logger.warning(f"Result too large to store for execution {execution_id}; storing item data placeholders.")
            for item in items:
                item.data = dict(OUTPUT_TOO_LARGE_NOTE)
            self._update_execution(execution_id, **fields, **output_fields())
    
    def _get_vault_should_save_output(self, vault_id: str) -> bool:
        """Get whether the vault is configured to save execution output"""
        if not vault_id:
            return False
        try:
            vault = self._container(self.settings.COSMOS_DB_CONTAINER_VAULTS).read_item(item=vault_id, partition_key=vault_id)
            return vault.get("save_execution_output", False)
        except Exception as e:
            logger.error(f"{self.name} error getting vault save output flag: {e}")
        return False
    
    # endregion
        
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals"""
        logger.info(f"{self.name} received signal {signum}")
        self.stop_event.set()
