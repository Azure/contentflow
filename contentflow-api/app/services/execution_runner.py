"""
Durable execution runner.

Every API replica runs one runner. It claims queued executions (and executions whose owner's
lease expired) from Cosmos DB, runs them, and records events, executor outputs and the terminal
state with ownership-fenced writes. This makes accepted work survive replica restarts, scale-in
and revision changes:

- a replica that stops gracefully drains in-flight work for ``EXECUTION_DRAIN_SECONDS`` and
  returns anything unfinished to the queue without consuming an attempt;
- a replica that dies stops renewing its leases, so another replica recovers the execution once
  the lease expires; after ``max_attempts`` the execution is failed instead of retried forever;
- cancellation is persisted and observed by the owning replica on its next heartbeat;
- legacy RUNNING records without a lease are detected and failed instead of staying RUNNING.
"""
import asyncio
import json
import logging
import os
import re
import socket
import time
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncContextManager, Callable, Optional

from contentflow.models import Content
from contentflow.pipeline import PipelineExecutor as ContentFlowPipelineExecutor
from contentflow.utils import make_safe_json, redact_text

from app.core.audit import audit
from app.models import ExecutionStatus, ExecutorStatus
from app.services.pipeline_definition import (
    apply_runtime_values,
    make_saved_pipeline_resolver,
    runnable_definition,
)
from app.services.pipeline_execution_service import PipelineExecutionService
from app.services.result_artifacts import ResultArtifactWriter

logger = logging.getLogger("contentflow.api.services.execution_runner")

FAILURE_EVENT_TYPES = {"failed", "error", "Error"}
EXECUTOR_EVENT_STATUS = {
    "executor_invoked": ExecutorStatus.RUNNING,
    "executor_completed": ExecutorStatus.COMPLETED,
    "executor_failed": ExecutorStatus.FAILED,
}

PipelineResolver = Callable[[dict], Optional[dict]]
# Builds the workflow from the runnable definition and the resolver for saved-pipeline references
PipelineFactory = Callable[[dict, PipelineResolver], AsyncContextManager[Any]]


def _default_pipeline_factory(definition: dict, resolver: PipelineResolver) -> AsyncContextManager[Any]:
    return ContentFlowPipelineExecutor.from_pipeline_definition_dict(pipeline_definition=definition,
                                                                    pipeline_resolver=resolver)


def _bounded(value: Any, max_bytes: int) -> Any:
    """JSON-safe, redacted value no larger than ``max_bytes`` when serialised."""
    if value is None:
        return None
    safe = make_safe_json(value)
    text = json.dumps(safe, default=str)
    if len(text.encode("utf-8")) <= max_bytes:
        return safe
    return {"truncated": True, "size_bytes": len(text.encode("utf-8")),
            "note": "Full output is available in the execution result artifact."}


class ExecutionRunner:
    def __init__(
        self,
        store: PipelineExecutionService,
        artifact_writer: Optional[ResultArtifactWriter] = None,
        pipeline_factory: PipelineFactory = _default_pipeline_factory,
        concurrency: int = 4,
        lease_seconds: int = 60,
        poll_interval: float = 2.0,
        drain_seconds: int = 240,
        max_events: int = 200,
        event_max_bytes: int = 4096,
        inline_result_max_bytes: int = 256 * 1024,
        owner_id: Optional[str] = None,
    ):
        self.store = store
        self.artifact_writer = artifact_writer
        self.pipeline_factory = pipeline_factory
        self.concurrency = max(1, concurrency)
        self.lease_seconds = max(5, lease_seconds)
        self.poll_interval = poll_interval
        self.drain_seconds = drain_seconds
        self.max_events = max_events
        self.event_max_bytes = event_max_bytes
        self.inline_result_max_bytes = inline_result_max_bytes
        default_owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self.owner = re.sub(r"[^A-Za-z0-9_.:-]", "-", owner_id or default_owner)

        self._tasks: dict[str, asyncio.Task] = {}
        self._attempts: dict[str, int] = {}
        self._cancel_reasons: dict[str, str] = {}
        self._event_counts: dict[str, int] = {}
        self._wakeup = asyncio.Event()
        self._stopping = False
        self._loop_task: Optional[asyncio.Task] = None

    # region lifecycle

    @property
    def is_running(self) -> bool:
        return self._loop_task is not None and not self._loop_task.done()

    @property
    def active_executions(self) -> list[str]:
        return list(self._tasks)

    def start(self) -> None:
        if not self.is_running:
            self._stopping = False
            self._loop_task = asyncio.create_task(self._poll_loop(), name="contentflow-execution-runner")
            logger.info(f"Execution runner started (owner={self.owner}, concurrency={self.concurrency})")

    def notify(self) -> None:
        """Wake the runner to claim newly accepted work immediately."""
        self._wakeup.set()

    async def stop(self) -> None:
        """Stop claiming, drain in-flight executions, then release whatever is still running."""
        self._stopping = True
        self._wakeup.set()
        if self._loop_task:
            await asyncio.gather(self._loop_task, return_exceptions=True)
        if self._tasks:
            logger.info(f"Draining {len(self._tasks)} execution(s) for up to {self.drain_seconds}s")
            _, pending = await asyncio.wait(list(self._tasks.values()), timeout=self.drain_seconds)
            for task in pending:
                execution_id = task.get_name().removeprefix("execution-")
                self._cancel_reasons[execution_id] = "shutdown"
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        logger.info("Execution runner stopped")

    def cancel_local(self, execution_id: str) -> bool:
        task = self._tasks.get(execution_id)
        if task is None:
            return False
        self._cancel_reasons[execution_id] = "cancel_requested"
        task.cancel()
        return True

    # endregion

    # region claiming

    async def _poll_loop(self) -> None:
        while not self._stopping:
            try:
                await self.poll_once()
            except Exception as e:
                logger.error(f"Execution runner poll failed: {type(e).__name__}: {redact_text(str(e))}")
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=self.poll_interval)
            except asyncio.TimeoutError:
                pass
            self._wakeup.clear()

    async def poll_once(self) -> int:
        """Claim and start as many executions as capacity allows. Returns the number started."""
        free = self.concurrency - len(self._tasks)
        if free <= 0 or self._stopping:
            return 0
        started = 0
        now = time.time()
        for candidate in await self.store.find_claimable(free, now):
            if self._stopping or len(self._tasks) >= self.concurrency:
                break
            if candidate["id"] not in self._tasks and await self._try_start(candidate, now):
                started += 1
        return started

    async def _try_start(self, candidate: dict, now: float) -> bool:
        execution_id = candidate["id"]
        recovering = candidate.get("status") == ExecutionStatus.RUNNING.value
        attempts = int(candidate.get("attempts") or 0) + 1
        max_attempts = int(candidate.get("max_attempts") or 3)

        doc = await self.store.claim(execution_id, self.owner, self.lease_seconds, now, attempts)
        if doc is None:
            return False

        if recovering:
            previous_owner = candidate.get("lease_owner") or "unknown"
            logger.warning(f"Recovering execution {execution_id} from expired lease (previous owner {previous_owner})")
            audit("execution.recovered", None, resource_type="execution", resource_id=execution_id,
                  previous_owner=previous_owner, attempt=attempts)
            await self._append_event(execution_id, "execution_recovered",
                                     data={"previous_owner": previous_owner, "attempt": attempts})

        if attempts > max_attempts:
            await self.store.finalize(execution_id, self.owner, ExecutionStatus.FAILED,
                                      error=f"Execution abandoned after {max_attempts} attempts")
            audit("execution.abandoned", None, outcome="failure", resource_type="execution", resource_id=execution_id)
            return False

        if not doc.get("pipeline_snapshot"):
            await self.store.finalize(execution_id, self.owner, ExecutionStatus.FAILED,
                                      error="Execution record was created by an earlier API version and cannot be replayed")
            return False

        self._attempts[execution_id] = attempts
        await self._append_event(execution_id, "execution_started", data={"owner": self.owner, "attempt": attempts})
        task = asyncio.create_task(self._execute(doc), name=f"execution-{execution_id}")
        self._tasks[execution_id] = task
        task.add_done_callback(lambda _t, eid=execution_id: self._forget(eid))
        return True

    def _forget(self, execution_id: str) -> None:
        self._tasks.pop(execution_id, None)
        self._attempts.pop(execution_id, None)
        self._cancel_reasons.pop(execution_id, None)
        self._event_counts.pop(execution_id, None)

    # endregion

    # region execution

    async def _heartbeat(self, execution_id: str, task: asyncio.Task) -> None:
        interval = max(1.0, self.lease_seconds / 3)
        while True:
            await asyncio.sleep(interval)
            try:
                doc = await self.store.renew_lease(execution_id, self.owner, self.lease_seconds, time.time())
            except Exception as e:
                logger.warning(f"Lease renewal failed for {execution_id}: {type(e).__name__}")
                continue
            if doc is None:
                logger.warning(f"Lost lease for execution {execution_id}; stopping local work")
                self._cancel_reasons[execution_id] = "lease_lost"
                task.cancel()
                return
            if doc.get("cancel_requested"):
                self._cancel_reasons[execution_id] = "cancel_requested"
                task.cancel()
                return

    async def _execute(self, doc: dict) -> None:
        execution_id = doc["id"]
        current = asyncio.current_task()
        heartbeat = asyncio.create_task(self._heartbeat(execution_id, current))
        started = time.monotonic()
        timeout = doc.get("timeout_seconds") or None
        status, error, outputs, artifact = ExecutionStatus.FAILED, None, None, None
        try:
            status, error, outputs, artifact = await asyncio.wait_for(self._run_pipeline(doc), timeout=timeout)
        except asyncio.TimeoutError:
            error = f"Execution timed out after {timeout} seconds"
        except asyncio.CancelledError:
            reason = self._cancel_reasons.get(execution_id, "shutdown")
            heartbeat.cancel()
            if reason == "cancel_requested":
                await self.store.finalize(execution_id, self.owner, ExecutionStatus.CANCELLED,
                                          error="Cancelled by request",
                                          duration_seconds=round(time.monotonic() - started, 3))
                audit("execution.cancelled", None, resource_type="execution", resource_id=execution_id)
            elif reason == "shutdown":
                await self._append_event(execution_id, "execution_released",
                                         data={"owner": self.owner, "reason": "replica shutting down"})
                released = await self.store.release(execution_id, self.owner, self._attempts.get(execution_id, 1))
                audit("execution.released", None, resource_type="execution", resource_id=execution_id,
                      owner=self.owner, released=released)
                logger.info(f"Released execution {execution_id} back to the queue (released={released})")
            return
        except Exception as e:
            logger.error(f"Execution {execution_id} failed: {type(e).__name__}", exc_info=True)
            error = redact_text(f"{type(e).__name__}: {e}")
        finally:
            heartbeat.cancel()

        finalized = await self.store.finalize(
            execution_id, self.owner, status, error=error, outputs=outputs, result_artifact=artifact,
            duration_seconds=round(time.monotonic() - started, 3),
        )
        if not finalized:
            logger.warning(f"Execution {execution_id} finished but this replica no longer owns it")
            return
        audit("execution.completed" if status == ExecutionStatus.COMPLETED else "execution.failed", None,
              outcome="success" if status == ExecutionStatus.COMPLETED else "failure",
              resource_type="execution", resource_id=execution_id, pipeline_id=doc.get("pipeline_id"))
        logger.info(f"Execution {execution_id} finished with status {status.value}")

    async def _run_pipeline(self, doc: dict):
        execution_id = doc["id"]
        inputs = doc.get("inputs") or {}
        definition = apply_runtime_values(
            runnable_definition(doc["pipeline_snapshot"], doc.get("pipeline_name")),
            inputs.get("parameters") or {},
            execution_id,
            doc["pipeline_id"],
        )
        # Saved pipelines referenced by subpipeline steps come only from the snapshots frozen at acceptance
        resolver = make_saved_pipeline_resolver(doc.get("subpipeline_snapshots") or {}, execution_id, doc["pipeline_id"])
        content = [Content(**item) for item in inputs.get("content") or []]

        final_output: Any = None
        failure: Optional[str] = None
        async with self.pipeline_factory(definition, resolver) as pipeline:
            async for event in pipeline.execute_stream(content):
                await self._record_event(execution_id, event)
                if event.event_type == "output" and event.data is not None:
                    final_output = event.data
                if event.event_type in FAILURE_EVENT_TYPES:
                    failure = redact_text(str(event.error or event.data or "Workflow failed"))

        if failure:
            return ExecutionStatus.FAILED, failure, None, None

        result = make_safe_json(final_output) if final_output is not None else []
        items = result if isinstance(result, list) else [result]
        payload = json.dumps({"execution_id": execution_id, "pipeline_id": doc["pipeline_id"],
                              "pipeline_revision": doc.get("pipeline_revision"), "content": items},
                             default=str).encode("utf-8")
        artifact = await self.artifact_writer.write(execution_id, payload) if self.artifact_writer else None
        outputs = {"content_count": len(items)}
        if len(payload) <= self.inline_result_max_bytes:
            outputs["content"] = items
        else:
            outputs["content_truncated"] = True
        return ExecutionStatus.COMPLETED, None, outputs, artifact

    async def _append_event(self, execution_id: str, event_type: str, executor_id: Optional[str] = None,
                            data: Any = None, error: Any = None, timestamp: Optional[str] = None,
                            additional_info: Any = None) -> None:
        event = {
            "event_type": event_type,
            "executor_id": executor_id,
            "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
            "data": _bounded(data, self.event_max_bytes),
            "error": redact_text(str(error)) if error is not None else None,
            "additional_info": _bounded(additional_info, 1024),
        }
        try:
            await self.store.append_event(execution_id, self.owner, event)
        except Exception as e:
            logger.warning(f"Could not record event for {execution_id}: {type(e).__name__}")

    async def _record_event(self, execution_id: str, event: Any) -> None:
        timestamp = event.timestamp.isoformat() if getattr(event, "timestamp", None) else None
        count = self._event_counts.get(execution_id, 0)
        if count < self.max_events:
            self._event_counts[execution_id] = count + 1
            await self._append_event(execution_id, event.event_type, event.executor_id,
                                     data=event.data, error=event.error, timestamp=timestamp,
                                     additional_info=getattr(event, "additional_info", None))
        elif count == self.max_events:
            self._event_counts[execution_id] = count + 1
            await self.store.mark_events_truncated(execution_id, self.owner)

        status = EXECUTOR_EVENT_STATUS.get(event.event_type)
        if event.executor_id and status is not None:
            output = {
                "executor_id": event.executor_id,
                "timestamp": timestamp,
                "status": status.value,
                "data": _bounded(event.data, self.event_max_bytes),
                "error": redact_text(str(event.error)) if event.error is not None else None,
            }
            try:
                await self.store.set_executor_output(execution_id, self.owner, event.executor_id, output)
            except Exception as e:
                logger.warning(f"Could not record executor output for {execution_id}: {type(e).__name__}")

    # endregion
