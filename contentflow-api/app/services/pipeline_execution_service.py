"""
Durable pipeline execution store.

Each execution record in Cosmos DB is a durable job. State changes use partial-document (patch)
operations guarded by filter predicates, so concurrent writers on different replicas cannot
overwrite each other:

- ``claim`` only succeeds for a pending job or a running job whose lease has expired;
- lease renewals, events, executor outputs and the terminal update only succeed while the caller
  still owns the lease (fencing);
- cancellation is a persisted flag observed by whichever replica owns the job.
"""
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from azure.cosmos import exceptions as cosmos_exceptions

from app.models import ExecutionStatus, Pipeline, PipelineExecution
from app.database.cosmos import CosmosDBClient
from .base_service import BaseService

logger = logging.getLogger("contentflow.api.services.pipeline_execution_service")

_CLAIMABLE = (
    "c.status = 'pending' OR (c.status = 'running' AND (NOT IS_DEFINED(c.lease_expires_at) "
    "OR IS_NULL(c.lease_expires_at) OR c.lease_expires_at < {now}))"
)


class IdempotencyConflictError(Exception):
    """The idempotency key was reused with a different request."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_pointer(segment: str) -> str:
    return segment.replace("~", "~0").replace("/", "~1")


def _quote(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


class PipelineExecutionService(BaseService):
    """Service for creating, reading and transitioning pipeline executions."""

    def __init__(self, cosmos: CosmosDBClient, container_name: str = "pipeline_executions"):
        super().__init__(cosmos, container_name)

    # region creation and reads

    async def create_execution(
        self,
        pipeline: Pipeline,
        yaml_snapshot: str,
        revision: int,
        inputs: Dict[str, Any],
        caller: Dict[str, Any],
        idempotency_key: Optional[str] = None,
        max_attempts: int = 3,
        timeout_seconds: Optional[float] = None,
        subpipeline_snapshots: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> tuple[PipelineExecution, bool]:
        """Persist an accepted execution. Returns (execution, created).

        ``subpipeline_snapshots`` freezes the saved pipelines referenced by subpipeline steps
        (``{pipeline_id: {name, revision, yaml}}``) so every attempt runs the same revisions.
        """
        subpipeline_snapshots = subpipeline_snapshots or {}
        request_sha256 = hashlib.sha256(
            json.dumps({"pipeline_id": pipeline.id, "inputs": inputs}, sort_keys=True, default=str).encode()
        ).hexdigest()
        if idempotency_key:
            digest = hashlib.sha256(f"{caller['object_id']}|{pipeline.id}|{idempotency_key}".encode()).hexdigest()
            execution_id = f"exec_{digest[:24]}"
        else:
            execution_id = f"exec_{uuid.uuid4().hex[:24]}"

        now = _now_iso()
        execution = PipelineExecution(
            id=execution_id,
            pipeline_id=pipeline.id,
            pipeline_name=pipeline.name,
            status=ExecutionStatus.PENDING,
            inputs=inputs,
            configuration={},
            pipeline_revision=revision,
            pipeline_yaml_sha256=hashlib.sha256(yaml_snapshot.encode()).hexdigest(),
            pipeline_snapshot=yaml_snapshot,
            subpipeline_snapshots=subpipeline_snapshots or None,
            subpipelines=[{"pipeline_id": pid, "name": s["name"], "revision": s.get("revision")}
                          for pid, s in sorted(subpipeline_snapshots.items())],
            idempotency_key=idempotency_key,
            request_sha256=request_sha256,
            caller=caller,
            created_by=caller.get("object_id"),
            max_attempts=max_attempts,
            timeout_seconds=timeout_seconds,
            queued_at=now,
            created_at=now,
            updated_at=now,
        )
        try:
            await self.create(execution.model_dump(mode="json"))
        except cosmos_exceptions.CosmosResourceExistsError:
            existing = await self.get_execution(execution_id)
            if existing is None or existing.request_sha256 != request_sha256:
                raise IdempotencyConflictError("Idempotency-Key was already used for a different request")
            return existing, False

        logger.info(f"Accepted pipeline execution {execution_id} for pipeline {pipeline.id} (revision {revision})")
        return execution, True

    async def get_execution(self, execution_id: str) -> Optional[PipelineExecution]:
        result = await self.get_by_id(execution_id)
        return PipelineExecution(**result) if result else None

    async def get_execution_history(
        self,
        pipeline_id: Optional[str] = None,
        limit: int = 20,
        created_by: Optional[str] = None,
    ) -> List[PipelineExecution]:
        conditions, params = [], [{"name": "@limit", "value": limit}]
        if pipeline_id:
            conditions.append("c.pipeline_id = @pipeline_id")
            params.append({"name": "@pipeline_id", "value": pipeline_id})
        if created_by:
            conditions.append("c.created_by = @created_by")
            params.append({"name": "@created_by", "value": created_by})
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        results = await self.query(f"SELECT TOP @limit * FROM c{where} ORDER BY c._ts DESC", params)
        return [PipelineExecution(**r) for r in results]

    # endregion

    # region durable job transitions

    async def _patch(self, execution_id: str, operations: list[dict], predicate: Optional[str] = None,
                     no_response: bool = False) -> Optional[dict]:
        """Apply a conditional patch. Returns None when the predicate does not hold or the item is gone."""
        try:
            result = await self.cosmos_container_client.patch_item(
                item=execution_id,
                partition_key=execution_id,
                patch_operations=operations,
                filter_predicate=predicate,
                no_response=no_response or None,
            )
        except cosmos_exceptions.CosmosHttpResponseError as e:
            if e.status_code in (404, 412):
                return None
            raise
        return {} if no_response or result is None else dict(result)

    @staticmethod
    def _owned(owner: str) -> str:
        return f"FROM c WHERE c.lease_owner = {_quote(owner)} AND c.status = 'running'"

    async def find_claimable(self, limit: int, now: float) -> List[Dict[str, Any]]:
        query = (
            "SELECT TOP @limit c.id, c.status, c.attempts, c.max_attempts, c.lease_owner, c.lease_expires_at "
            f"FROM c WHERE {_CLAIMABLE.format(now='@now')} ORDER BY c._ts ASC"
        )
        return await self.query(query, [{"name": "@limit", "value": limit}, {"name": "@now", "value": now}])

    async def claim(self, execution_id: str, owner: str, lease_seconds: int, now: float, attempts: int) -> Optional[dict]:
        iso = _now_iso()
        operations = [
            {"op": "set", "path": "/status", "value": ExecutionStatus.RUNNING.value},
            {"op": "set", "path": "/lease_owner", "value": owner},
            {"op": "set", "path": "/lease_expires_at", "value": now + lease_seconds},
            {"op": "set", "path": "/heartbeat_at", "value": iso},
            {"op": "set", "path": "/attempts", "value": attempts},
            {"op": "set", "path": "/updated_at", "value": iso},
        ]
        doc = await self._patch(execution_id, operations, f"FROM c WHERE {_CLAIMABLE.format(now=repr(float(now)))}")
        if doc is not None and not doc.get("started_at"):
            await self._patch(execution_id, [{"op": "set", "path": "/started_at", "value": iso}],
                              self._owned(owner), no_response=True)
            doc["started_at"] = iso
        return doc

    async def renew_lease(self, execution_id: str, owner: str, lease_seconds: int, now: float) -> Optional[dict]:
        operations = [
            {"op": "set", "path": "/lease_expires_at", "value": now + lease_seconds},
            {"op": "set", "path": "/heartbeat_at", "value": _now_iso()},
        ]
        return await self._patch(execution_id, operations, self._owned(owner))

    async def append_event(self, execution_id: str, owner: str, event: dict) -> bool:
        operations = [
            {"op": "add", "path": "/events/-", "value": event},
            {"op": "incr", "path": "/event_count", "value": 1},
        ]
        return await self._patch(execution_id, operations, self._owned(owner), no_response=True) is not None

    async def mark_events_truncated(self, execution_id: str, owner: str) -> None:
        await self._patch(execution_id, [{"op": "set", "path": "/events_truncated", "value": True}],
                          self._owned(owner), no_response=True)

    async def set_executor_output(self, execution_id: str, owner: str, executor_id: str, output: dict) -> bool:
        operations = [{"op": "set", "path": f"/executor_outputs/{_json_pointer(executor_id)}", "value": output}]
        return await self._patch(execution_id, operations, self._owned(owner), no_response=True) is not None

    async def finalize(
        self,
        execution_id: str,
        owner: str,
        status: ExecutionStatus,
        error: Optional[str] = None,
        outputs: Optional[dict] = None,
        result_artifact: Optional[dict] = None,
        duration_seconds: Optional[float] = None,
    ) -> bool:
        """Set the terminal state together with its result descriptor in one atomic operation."""
        iso = _now_iso()
        operations = [
            {"op": "set", "path": "/status", "value": status.value},
            {"op": "set", "path": "/completed_at", "value": iso},
            {"op": "set", "path": "/updated_at", "value": iso},
            {"op": "set", "path": "/error", "value": error},
            {"op": "set", "path": "/outputs", "value": outputs},
            {"op": "set", "path": "/result_artifact", "value": result_artifact},
            {"op": "set", "path": "/duration_seconds", "value": duration_seconds},
            {"op": "set", "path": "/lease_owner", "value": None},
            {"op": "set", "path": "/lease_expires_at", "value": None},
        ]
        return await self._patch(execution_id, operations, self._owned(owner), no_response=True) is not None

    async def release(self, execution_id: str, owner: str, attempts: int) -> bool:
        """Return an owned job to the queue (graceful shutdown) without consuming an attempt."""
        operations = [
            {"op": "set", "path": "/status", "value": ExecutionStatus.PENDING.value},
            {"op": "set", "path": "/lease_owner", "value": None},
            {"op": "set", "path": "/lease_expires_at", "value": None},
            {"op": "set", "path": "/attempts", "value": max(0, attempts - 1)},
            {"op": "set", "path": "/updated_at", "value": _now_iso()},
        ]
        return await self._patch(execution_id, operations, self._owned(owner), no_response=True) is not None

    async def request_cancel(self, execution_id: str, requested_by: str) -> str:
        """Cancel a pending job immediately, or flag a running job for its owner to stop.

        Returns ``cancelled``, ``cancelling`` or ``terminal``.
        """
        iso = _now_iso()
        cancelled = await self._patch(execution_id, [
            {"op": "set", "path": "/status", "value": ExecutionStatus.CANCELLED.value},
            {"op": "set", "path": "/cancel_requested", "value": True},
            {"op": "set", "path": "/cancel_requested_by", "value": requested_by},
            {"op": "set", "path": "/completed_at", "value": iso},
            {"op": "set", "path": "/updated_at", "value": iso},
        ], "FROM c WHERE c.status = 'pending'", no_response=True)
        if cancelled is not None:
            return "cancelled"
        flagged = await self._patch(execution_id, [
            {"op": "set", "path": "/cancel_requested", "value": True},
            {"op": "set", "path": "/cancel_requested_by", "value": requested_by},
            {"op": "set", "path": "/updated_at", "value": iso},
        ], "FROM c WHERE c.status = 'running'", no_response=True)
        return "cancelling" if flagged is not None else "terminal"

    # endregion
