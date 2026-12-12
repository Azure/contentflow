"""
Input source worker for loading and discovering content.

This module implements the InputSourceWorker that:
- Continuously runs with per-executor polling intervals
- Polls Cosmos DB for pipelines associated with enabled vaults
- Runs only the pipeline revision that may run (approved revision when PIPELINE_APPROVAL_REQUIRED)
  and keeps one ``skipped`` vault execution record per distinct skip condition when it can't
- Uses a renewed, ownership-checked distributed lock to prevent concurrent crawls of a pipeline
- Executes the pipeline's input executor from the last crawl checkpoint
- Creates one content processing task per discovered batch and sends it to the processing queue
- Advances the checkpoint only when a crawl completed and every batch was queued, to the crawl start
  (whole second) minus CHECKPOINT_OVERLAP_SECONDS, and remembers the items queued inside that overlap
  window so the next crawl doesn't queue them again
"""
import asyncio
import contextlib
import hashlib
import logging
import os
import signal
import socket
import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import AsyncGenerator, Optional, List, Dict, Any

from azure.core import MatchConditions
from azure.identity import ChainedTokenCredential
from azure.cosmos import CosmosClient
from azure.cosmos.exceptions import (
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

from contentflow.executors import BaseExecutor, InputExecutor
from contentflow.executors.executor_config import ExecutorInstanceConfig
from contentflow.models import Content
from contentflow.executors import ExecutorRegistry
from contentflow.utils import get_azure_credential, make_safe_json, redact_text

from app.models import ContentProcessingTask, TaskPriority
from app.pipeline_definition import (
    SKIP_NO_INPUT,
    PipelineNotRunnableError,
    RunnableDefinition,
    apply_execution_values,
    resolve_subpipelines,
    select_runnable_definition,
)
from app.queue_client import TaskQueueClient
from app.settings import WorkerSettings

logger = logging.getLogger("contentflow.worker.source_worker")

CRAWL_COMPLETED = "completed"
CRAWL_FAILED = "failed"
CRAWL_INTERRUPTED = "interrupted"
CRAWL_INCOMPLETE = "incomplete"
MAX_ERROR_LENGTH = 4000
# Bound for the remembered items of the overlap window (keeps the checkpoint document small)
MAX_BOUNDARY_ITEMS = 5000


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _last_modified(item: Content) -> Optional[datetime]:
    """The item's last-modified time as reported by the input executor (``id.metadata.last_modified``)."""
    metadata = getattr(item.id, "metadata", None) or {}
    value = metadata.get("last_modified") if isinstance(metadata, dict) else None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return _parse_time(value)


def _boundary_key(item: Content) -> Optional[tuple[str, datetime]]:
    """Identity of one version of a discovered item (canonical id, last modified, size), or None when the
    executor reports no last-modified time."""
    last_modified = _last_modified(item)
    if last_modified is None:
        return None
    metadata = item.id.metadata if isinstance(item.id.metadata, dict) else {}
    raw = f"{item.id.canonical_id}|{last_modified.isoformat()}|{metadata.get('size', '')}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32], last_modified


def _truncate(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    text = redact_text(str(text))
    return text if len(text) <= MAX_ERROR_LENGTH else text[:MAX_ERROR_LENGTH] + "… (truncated)"


@dataclass
class PipelineLock:
    """A discovery lock held by this process."""
    pipeline_id: str
    lock_id: str
    etag: Optional[str]
    renewed_at: float
    lost: bool = False


class InputSourceWorker:
    """
    Worker process for loading content from input sources.
    
    This worker:
    1. Continuously runs with a scheduler that tracks next execution time per pipeline
    2. Uses per-executor polling intervals from executor settings
    3. Implements distributed locking via Cosmos DB to prevent concurrent crawls
    4. Polls Cosmos DB for pipelines associated with enabled vaults
    5. Selects the pipeline revision that may run and finds its input executor
    6. Executes the input executor to discover content
    7. Creates a ContentProcessingTask for each discovered batch
    8. Sends processing tasks to the queue
    """
    
    def __init__(
        self,
        worker_id: int,
        settings: WorkerSettings,
        stop_event
    ):
        """
        Initialize the input source worker.
        
        Args:
            worker_id: Unique worker identifier
            settings: Worker configuration settings
            stop_event: Multiprocessing event for graceful shutdown
        """
        self.worker_id = worker_id
        self.settings = settings
        self.stop_event = stop_event
        self.name = f"InputSourceWorker-{worker_id}"
        self.identity = f"{self.name}@{socket.gethostname()}"
        # Unique per process instance: lock ownership must not collide across replicas or restarts
        self.owner_id = f"{self.identity}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        
        # Azure clients (initialized in run)
        self.credential: Optional[ChainedTokenCredential] = None
        self.queue_client: Optional[TaskQueueClient] = None
        self.cosmos_client: Optional[CosmosClient] = None
        self.executor_registry: Optional[ExecutorRegistry] = None
        
        # Scheduling: Track next execution time for each pipeline
        # Key: pipeline_id, Value: next_execution_time (datetime)
        self.pipeline_schedule: Dict[str, datetime] = {}
        
        # Map of pipeline to vault
        # Key: pipeline_id, Value: vault_id
        self.pipeline_vaults: Dict[str, str] = {}
        
        # Track polling intervals per pipeline (refreshed from the input executor on every run)
        # Key: pipeline_id, Value: polling_interval_seconds
        self.pipeline_intervals: Dict[str, int] = {}
        
        logger.info(f"Initialized {self.name}")
    
    def run(self):
        """Main worker loop with continuous scheduling"""
        logger.info(f"{self.name} starting...")
        
        # Setup signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        
        try:
            # Initialize Azure clients
            self._initialize_clients()
            
            # Main continuous scheduling loop
            while not self.stop_event.is_set():
                try:
                    # Refresh pipeline list and schedule
                    self._refresh_pipeline_schedule()
                    
                    # Process pipelines that are ready for execution
                    asyncio.run(self._process_ready_pipelines())
                    
                    # Sleep briefly between schedule checks
                    if not self.stop_event.is_set():
                        self.stop_event.wait(self.settings.SCHEDULER_SLEEP_INTERVAL_SECONDS)
                        
                except Exception as e:
                    logger.error(f"{self.name} error in scheduling loop: {e}")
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
        
        self.executor_registry = ExecutorRegistry.load_default_catalog()  # Load default executors
        
        logger.info(f"{self.name} clients initialized")
    
    def _container(self, name: str):
        database = self.cosmos_client.get_database_client(self.settings.COSMOS_DB_NAME)
        return database.get_container_client(name)
    
    # region scheduling
    
    def _refresh_pipeline_schedule(self):
        """Refresh the list of pipelines and their schedules"""
        try:
            # Get pipelines with vaults
            vault_pipelines = self._get_pipelines_with_vaults()
            
            current_time = _now()
            
            for vault_id, pipeline_id in vault_pipelines:
                self.pipeline_vaults[pipeline_id] = vault_id
                
                # If pipeline is new to schedule, schedule it for immediate execution (first run).
                # The polling interval is read from the input executor on every run.
                if pipeline_id not in self.pipeline_schedule:
                    self.pipeline_intervals[pipeline_id] = self.settings.DEFAULT_POLLING_INTERVAL_SECONDS
                    self.pipeline_schedule[pipeline_id] = current_time
                    logger.info(f"{self.name} added pipeline {pipeline_id} (vault {vault_id})")
            
            # Remove pipelines that are no longer active
            active_pipeline_ids = set([pipeline_id for _, pipeline_id in vault_pipelines])
            inactive_pipeline_ids = set(self.pipeline_schedule.keys()) - active_pipeline_ids
            
            for inactive_id in inactive_pipeline_ids:
                self.pipeline_schedule.pop(inactive_id, None)
                self.pipeline_intervals.pop(inactive_id, None)
                self.pipeline_vaults.pop(inactive_id, None)
                logger.info(f"{self.name} removed inactive pipeline {inactive_id}")
                
        except Exception as e:
            logger.error(f"{self.name} error refreshing pipeline schedule: {e}")
            logger.error(traceback.format_exc())
    
    def _polling_interval(self, input_executor_config: Optional[Dict[str, Any]]) -> int:
        """Polling interval from the input executor's settings, or DEFAULT_POLLING_INTERVAL_SECONDS."""
        settings = (input_executor_config or {}).get('settings') or {}
        interval = settings.get('polling_interval_seconds')
        try:
            interval = int(interval) if interval is not None and not isinstance(interval, bool) else None
        except (TypeError, ValueError):
            interval = None
        if interval and interval > 0:
            return interval
        return self.settings.DEFAULT_POLLING_INTERVAL_SECONDS
    
    async def _process_ready_pipelines(self):
        """Process pipelines that are ready for execution"""
        for pipeline_id, next_execution_time in list(self.pipeline_schedule.items()):
            if self.stop_event.is_set():
                break
            
            current_time = _now()
            if current_time < next_execution_time:
                continue
            
            try:
                next_time = await self._run_pipeline_discovery(pipeline_id, current_time)
                if next_time is not None and pipeline_id in self.pipeline_schedule:
                    self.pipeline_schedule[pipeline_id] = next_time
                    logger.debug(f"{self.name} next discovery for {pipeline_id} at {next_time.isoformat()}")
            except Exception as e:
                logger.error(f"{self.name} error processing pipeline {pipeline_id}: {e}")
                logger.error(traceback.format_exc())
                # Don't hammer a failing pipeline; try again after one polling interval
                interval = self.pipeline_intervals.get(pipeline_id, self.settings.DEFAULT_POLLING_INTERVAL_SECONDS)
                if pipeline_id in self.pipeline_schedule:
                    self.pipeline_schedule[pipeline_id] = current_time + timedelta(seconds=interval)
    
    async def _run_pipeline_discovery(self, pipeline_id: str, current_time: datetime) -> Optional[datetime]:
        """
        Run one scheduled discovery for a pipeline.
        
        Returns:
            The next time to run discovery, or None to retry on the next scheduler loop (lock busy)
        """
        interval = self.pipeline_intervals.get(pipeline_id, self.settings.DEFAULT_POLLING_INTERVAL_SECONDS)
        pipeline = self._get_pipeline_by_id(pipeline_id)
        if not pipeline:
            return current_time + timedelta(seconds=interval)
        
        try:
            runnable = select_runnable_definition(pipeline, self.settings.PIPELINE_APPROVAL_REQUIRED)
            input_executor_config = self._find_input_executor(runnable.definition)
            if not input_executor_config:
                raise PipelineNotRunnableError(
                    SKIP_NO_INPUT,
                    f"Pipeline '{runnable.pipeline_name}' (revision {runnable.revision}) has no input executor, "
                    "so the vault cannot discover content.",
                )
            # Don't discover (and advance the checkpoint) while a saved sub-pipeline can't run: the batches
            # would only be skipped by the processing workers.
            resolve_subpipelines(runnable.document, self._load_pipeline,
                                 self.settings.PIPELINE_APPROVAL_REQUIRED, "discovery-check", pipeline_id)
        except PipelineNotRunnableError as e:
            logger.warning(f"{self.name} skipping pipeline {pipeline_id}: {e.message}")
            self._record_skipped(pipeline, e)
            return current_time + timedelta(seconds=interval)
        
        interval = self._polling_interval(input_executor_config)
        self.pipeline_intervals[pipeline_id] = interval
        
        lock = self._acquire_lock(pipeline_id)
        if lock is None:
            logger.debug(f"{self.name} could not acquire lock for pipeline {pipeline_id}, another worker is crawling it")
            return None
        try:
            return await self._process_pipeline(pipeline, runnable, input_executor_config, interval, lock)
        finally:
            self._release_lock(lock)
    
    # endregion
    
    # region locking
    
    def _locks_container(self):
        return self._container(self.settings.COSMOS_DB_CONTAINER_VAULT_EXECUTION_LOCKS)
    
    def _lock_document(self, pipeline_id: str, lock_id: str, locked_at: Optional[str] = None) -> Dict[str, Any]:
        now = _now().isoformat()
        return {
            "id": lock_id,
            "pipeline_id": pipeline_id,
            "vault_id": self.pipeline_vaults.get(pipeline_id),
            "worker_id": self.identity,
            "owner_id": self.owner_id,
            "locked_at": locked_at or now,
            "renewed_at": now,
            # Cosmos DB removes an abandoned lock after this many seconds without a write (container
            # defaultTtl = -1). Correctness doesn't depend on it: stale locks are also detected by age.
            "ttl": self.settings.LOCK_TTL_SECONDS,
        }
    
    def _lock_age_seconds(self, lock_doc: Dict[str, Any]) -> float:
        """Seconds since the lock was last written (server timestamp ``_ts`` when available)."""
        ts = lock_doc.get("_ts")
        if isinstance(ts, (int, float)):
            return time.time() - float(ts)
        written = _parse_time(lock_doc.get("renewed_at") or lock_doc.get("locked_at"))
        if written is None:
            return float("inf")
        return (_now() - written).total_seconds()
    
    def _acquire_lock(self, pipeline_id: str) -> Optional[PipelineLock]:
        """
        Attempt to acquire the distributed discovery lock for a pipeline.
        
        The lock is created if absent. A lock that hasn't been renewed for LOCK_TTL_SECONDS is
        taken over with an ETag-conditional replace, so exactly one contender wins.
        
        Returns:
            The lock if acquired, otherwise None
        """
        lock_id = f"pipeline_{pipeline_id}_lock"
        try:
            container = self._locks_container()
            for _ in range(3):
                try:
                    created = container.create_item(self._lock_document(pipeline_id, lock_id))
                    logger.debug(f"{self.name} acquired lock for pipeline {pipeline_id}")
                    return PipelineLock(pipeline_id, lock_id, (created or {}).get("_etag"), time.monotonic())
                except CosmosResourceExistsError:
                    pass
                
                try:
                    existing = container.read_item(item=lock_id, partition_key=lock_id)
                except CosmosResourceNotFoundError:
                    continue  # released or expired in between; try to create again
                
                age_seconds = self._lock_age_seconds(existing)
                owned = existing.get("owner_id") == self.owner_id
                if not owned and age_seconds <= self.settings.LOCK_TTL_SECONDS:
                    logger.debug(f"{self.name} pipeline {pipeline_id} locked by {existing.get('worker_id')}")
                    return None
                
                if not owned:
                    logger.warning(
                        f"{self.name} taking over stale lock for pipeline {pipeline_id} held by "
                        f"{existing.get('worker_id')} (age {age_seconds:.0f}s)"
                    )
                try:
                    replaced = container.replace_item(
                        item=lock_id,
                        body=self._lock_document(pipeline_id, lock_id),
                        etag=existing.get("_etag"),
                        match_condition=MatchConditions.IfNotModified,
                    )
                    return PipelineLock(pipeline_id, lock_id, (replaced or {}).get("_etag"), time.monotonic())
                except CosmosResourceNotFoundError:
                    continue
                except CosmosHttpResponseError as e:
                    if e.status_code == 412:
                        return None  # another worker took it over first
                    raise
            return None
        except Exception as e:
            logger.error(f"{self.name} error acquiring lock: {e}")
            logger.error(traceback.format_exc())
            return None
    
    def _renew_lock(self, lock: PipelineLock, force: bool = False) -> bool:
        """
        Keep the lock alive during a long crawl (at most every third of LOCK_TTL_SECONDS).
        
        Returns:
            False if the lock was lost (taken over or removed); the crawl must stop
        """
        if lock.lost:
            return False
        if not force and time.monotonic() - lock.renewed_at < self.settings.LOCK_TTL_SECONDS / 3:
            return True
        try:
            container = self._locks_container()
            existing = container.read_item(item=lock.lock_id, partition_key=lock.lock_id)
            if existing.get("owner_id") != self.owner_id:
                lock.lost = True
                return False
            body = self._lock_document(lock.pipeline_id, lock.lock_id, locked_at=existing.get("locked_at"))
            replaced = container.replace_item(
                item=lock.lock_id,
                body=body,
                etag=existing.get("_etag"),
                match_condition=MatchConditions.IfNotModified,
            )
            lock.etag = (replaced or {}).get("_etag")
            lock.renewed_at = time.monotonic()
            return True
        except CosmosResourceNotFoundError:
            lock.lost = True
            return False
        except CosmosHttpResponseError as e:
            if e.status_code == 412:
                lock.lost = True
                return False
            logger.warning(f"{self.name} could not renew lock for {lock.pipeline_id}: {e}")
            return True
        except Exception as e:
            logger.warning(f"{self.name} could not renew lock for {lock.pipeline_id}: {e}")
            return True
    
    def _release_lock(self, lock: PipelineLock):
        """Release the lock if this process still owns it."""
        try:
            container = self._locks_container()
            existing = container.read_item(item=lock.lock_id, partition_key=lock.lock_id)
            if existing.get("owner_id") != self.owner_id:
                logger.warning(f"{self.name} lock for {lock.pipeline_id} is now owned by {existing.get('worker_id')}; not releasing")
                return
            container.delete_item(
                item=lock.lock_id,
                partition_key=lock.lock_id,
                etag=existing.get("_etag"),
                match_condition=MatchConditions.IfNotModified,
            )
            logger.debug(f"{self.name} released lock for pipeline {lock.pipeline_id}")
        except CosmosResourceNotFoundError:
            logger.debug(f"{self.name} lock for pipeline {lock.pipeline_id} already released")
        except CosmosHttpResponseError as e:
            if e.status_code == 412:
                logger.warning(f"{self.name} lock for {lock.pipeline_id} changed owner before release")
            else:
                logger.error(f"{self.name} error releasing lock: {e}")
        except Exception as e:
            logger.error(f"{self.name} error releasing lock: {e}")
            logger.error(traceback.format_exc())
    
    # endregion
    
    def _get_pipeline_by_id(self, pipeline_id: str) -> Optional[Dict[str, Any]]:
        """Get pipeline by ID from Cosmos DB"""
        try:
            return self._container(self.settings.COSMOS_DB_CONTAINER_PIPELINES).read_item(
                item=pipeline_id,
                partition_key=pipeline_id
            )
        except CosmosResourceNotFoundError:
            logger.warning(f"{self.name} pipeline {pipeline_id} not found")
            return None
        except Exception as e:
            logger.error(f"{self.name} error getting pipeline: {e}")
            return None
    
    def _load_pipeline(self, pipeline_id: str) -> Optional[Dict[str, Any]]:
        """Pipeline document or None if it doesn't exist; other errors propagate (retried next interval)."""
        try:
            return self._container(self.settings.COSMOS_DB_CONTAINER_PIPELINES).read_item(
                item=pipeline_id,
                partition_key=pipeline_id
            )
        except CosmosResourceNotFoundError:
            return None
    
    def _get_pipelines_with_vaults(self) -> List[tuple[str, str]]:
        """Get enabled pipelines that have associated vaults"""
        try:
            vaults_container = self._container(self.settings.COSMOS_DB_CONTAINER_VAULTS)
            vault_pipelines = list(vaults_container.query_items(
                query="SELECT DISTINCT c.id, c.pipeline_id FROM c WHERE c.enabled = true",
                enable_cross_partition_query=True
            ))
            return [(vp["id"], vp["pipeline_id"]) for vp in vault_pipelines]
            
        except Exception as e:
            logger.error(f"{self.name} error querying pipelines: {e}")
            logger.error(traceback.format_exc())
            return []
    
    async def _process_pipeline(
        self,
        pipeline: Dict[str, Any],
        runnable: RunnableDefinition,
        input_executor_config: Dict[str, Any],
        interval: int,
        lock: PipelineLock,
    ) -> datetime:
        """
        Crawl a pipeline's input executor from its checkpoint and queue every discovered batch.
        
        Returns:
            The next time to run discovery
        """
        pipeline_id = pipeline.get('id')
        pipeline_name = pipeline.get('name')
        executor_id = input_executor_config.get('id')
        
        # Another process (any replica) may have crawled this pipeline within the interval
        state = self._get_checkpoint_document(pipeline_id, executor_id)
        checkpoint_timestamp = _parse_time(state.get("checkpoint_timestamp")) if state else None
        last_started = _parse_time(state.get("last_crawl_started_at")) if state else None
        reference = max([t for t in (checkpoint_timestamp, last_started) if t is not None], default=None)
        crawl_start = _now()
        if reference is not None and crawl_start < reference + timedelta(seconds=interval):
            logger.debug(f"{self.name}: pipeline '{pipeline_name}' was crawled at {reference.isoformat()}; not due yet")
            return reference + timedelta(seconds=interval)
        
        if checkpoint_timestamp is not None and "checkpoint_overlap_seconds" not in state:
            # Checkpoint written by an earlier worker version (raw crawl start): apply the overlap so items
            # committed in the same second as that crawl, and missed by it, are discovered now
            checkpoint_timestamp = self._overlapped_checkpoint(checkpoint_timestamp)
        previous_keys = set((state or {}).get("boundary_items") or [])
        # The checkpoint this crawl saves if it completes, and the items it must remember for it
        new_checkpoint = self._overlapped_checkpoint(crawl_start)
        boundary: Dict[str, datetime] = {}
        
        logger.info(
            f"{self.name}: crawling pipeline '{pipeline_name}' (revision {runnable.revision}) "
            f"from checkpoint {checkpoint_timestamp.isoformat() if checkpoint_timestamp else 'none (full crawl)'}"
        )
        
        status, error = CRAWL_COMPLETED, None
        items_queued = batches_queued = batches_failed = duplicates = 0
        crawl_id = f"crawl_{uuid.uuid4().hex[:12]}"
        settings = apply_execution_values(input_executor_config.get('settings') or {}, crawl_id, pipeline_id)
        
        def remember(key_and_time: Optional[tuple[str, datetime]]):
            if key_and_time is not None and key_and_time[1] > new_checkpoint:
                boundary[key_and_time[0]] = key_and_time[1]
        
        try:
            executor = self._create_executor(input_executor_config.get('type'), executor_id, settings)
            if not executor or not isinstance(executor, InputExecutor):
                raise TypeError(
                    f"Executor '{executor_id}' of type '{input_executor_config.get('type')}' is not an input executor "
                    "that supports crawling"
                )
            
            async with contextlib.aclosing(self._crawl(executor, checkpoint_timestamp)) as batches:
                async for content_items in batches:
                    if content_items is None:
                        break  # end of crawl
                    
                    if not self._renew_lock(lock):
                        status, error = CRAWL_INTERRUPTED, "Discovery lock lost during the crawl"
                        logger.warning(f"{self.name}: lost the lock for '{pipeline_name}'; stopping the crawl")
                        break
                    
                    # Items the previous crawl queued inside its overlap window are returned again; drop them
                    fresh = []
                    for item in content_items:
                        key = _boundary_key(item)
                        if key is not None and key[0] in previous_keys:
                            duplicates += 1
                            remember(key)
                        else:
                            fresh.append(item)
                    
                    # Content may have been retrieved from the source but filtered out by the input executor
                    if fresh:
                        try:
                            self._create_processing_task(pipeline, runnable, fresh, executor_id)
                            batches_queued += 1
                            items_queued += len(fresh)
                            for item in fresh:
                                remember(_boundary_key(item))
                        except Exception as e:
                            batches_failed += 1
                            error = _truncate(f"Failed to queue a batch of {len(fresh)} item(s): {e}")
                            logger.error(f"{self.name}: {error}")
                    
                    if self.stop_event.is_set():
                        status, error = CRAWL_INTERRUPTED, "Worker stopped during the crawl"
                        break
        except Exception as e:
            status, error = CRAWL_FAILED, _truncate(f"{type(e).__name__}: {e}")
            logger.error(f"{self.name}: crawl of pipeline '{pipeline_name}' failed: {error}")
            logger.debug(traceback.format_exc())
            self._create_failed_execution_record(pipeline_id, pipeline_name, error, interval, runnable.revision)
        
        if status == CRAWL_COMPLETED and batches_failed:
            status = CRAWL_INCOMPLETE
        
        logger.info(
            f"{self.name}: crawl of '{pipeline_name}' {status}: queued {batches_queued} batch(es) "
            f"with {items_queued} item(s), {batches_failed} batch(es) failed, "
            f"{duplicates} item(s) already queued by the previous crawl"
        )
        
        # Only a complete crawl advances the checkpoint; otherwise the next crawl starts from the old one
        self._save_crawl_state(
            pipeline_id=pipeline_id,
            executor_id=executor_id,
            previous=state,
            crawl_start=crawl_start,
            new_checkpoint=new_checkpoint,
            boundary=boundary,
            status=status,
            items_queued=items_queued,
            batches_queued=batches_queued,
            batches_failed=batches_failed,
            duplicates=duplicates,
            error=error,
            revision=runnable.revision,
        )
        return crawl_start + timedelta(seconds=interval)
    
    def _overlapped_checkpoint(self, moment: datetime) -> datetime:
        """``moment`` floored to the whole second (sources such as Blob Storage report last-modified times in
        whole seconds) minus CHECKPOINT_OVERLAP_SECONDS (clock skew and commit latency)."""
        overlap = max(1, int(self.settings.CHECKPOINT_OVERLAP_SECONDS))
        return moment.replace(microsecond=0) - timedelta(seconds=overlap)
    
    def _find_input_executor(self, definition: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Find the first input executor (catalog category ``input``) in a pipeline definition"""
        for executor in definition.get('executors') or []:
            if not isinstance(executor, dict):
                continue
            executor_type = str(executor.get('type', '')).lower()
            executor_info = self.executor_registry.get_executor_info(executor_type)
            if executor_info and executor_info.category == 'input':
                logger.debug(f"{self.name} found input executor: {executor.get('id')}")
                return executor
        return None
    
    async def _crawl(self, executor: InputExecutor, checkpoint_timestamp: Optional[datetime]) -> AsyncGenerator[Optional[List[Content]], None]:
        """Yield discovered batches; ``None`` marks the end of the crawl."""
        logger.debug(f"{self.name}: crawling {executor.id} with checkpoint {checkpoint_timestamp}")
        async for batch, has_more in executor.crawl(checkpoint_timestamp=checkpoint_timestamp):
            if batch is not None:
                yield batch
            if batch is None and has_more is False:
                yield None
                return
    
    def _create_executor(self, executor_type: str, executor_id: str, settings: Dict[str, Any]) -> BaseExecutor:
        """Create an executor instance"""
        instance_config = ExecutorInstanceConfig(
            id=executor_id,
            type=executor_type,
            settings=settings
        )
        return self.executor_registry.create_executor_instance(
            executor_id=executor_type,
            instance_config=instance_config
        )
    
    def _create_execution_id(self) -> str:
        """Generate a unique execution ID"""
        return f"exec_{uuid.uuid4().hex[:12]}"
    
    def _create_processing_task(
        self,
        pipeline: Dict[str, Any],
        runnable: RunnableDefinition,
        content: List[Content],
        executed_input_executor: str
    ):
        """Create the vault execution record and queue a content processing task"""
        execution_id = self._create_execution_id()
        vault_id = self.pipeline_vaults.get(pipeline['id'], None)
        
        processing_task = ContentProcessingTask(
            task_id=f"task_{uuid.uuid4().hex[:12]}",
            priority=TaskPriority.NORMAL,
            pipeline_id=pipeline['id'],
            pipeline_name=pipeline['name'],
            pipeline_revision=runnable.revision,
            vault_id=vault_id,
            execution_id=execution_id,
            content=content,
            executed_input_executor=executed_input_executor,  # Mark which executor was already run
            max_retries=self.settings.MAX_TASK_RETRIES
        )
        
        self._create_execution_record(execution_id, processing_task)
        try:
            self.queue_client.send_content_processing_task(processing_task)
        except Exception as e:
            logger.error(f"{self.name} error sending processing task to queue: {e}")
            self._mark_execution_failed(execution_id, f"Failed to queue the batch: {e}")
            raise
        
        logger.debug(f"{self.name} created processing task for {len(content)} content items")
        
    def _create_execution_record(
        self,
        execution_id: str,
        task: ContentProcessingTask
    ):
        """Create execution record in Cosmos DB"""
        now = _now().isoformat()
        execution = {
            "id": execution_id,
            "pipeline_id": task.pipeline_id,
            "pipeline_name": task.pipeline_name,
            "pipeline_revision": task.pipeline_revision,
            "vault_id": self.pipeline_vaults.get(task.pipeline_id, None),
            "status": "pending",
            "status_message": f"Task queued for processing with input content of size {len(task.content)}",
            "task_id": task.task_id,
            "source_worker_id": self.identity,
            "content": [make_safe_json(c) for c in task.content],
            "number_of_items": len(task.content) if task.content else 0,
            "attempts": 0,
            "created_at": now,
            "created_by": self.identity,
            "updated_at": now,
            "started_at": None,
            "completed_at": None,
            "error": None,
            "executor_outputs": {},
            "events": []
        }
        self._container(self.settings.COSMOS_DB_CONTAINER_VAULT_EXECUTIONS).create_item(execution)
        logger.debug(f"{self.name} created execution record {execution_id}")
    
    def _create_status_record(
        self,
        record_id: str,
        pipeline_id: str,
        pipeline_name: str,
        status_message: str,
        error: str,
        revision: Optional[int] = None,
        status: str = "failed",
        **extra,
    ) -> bool:
        """Create a vault execution record that isn't backed by a queue message.
        Returns False if a record with this id already exists."""
        vault_id = self.pipeline_vaults.get(pipeline_id)
        if not vault_id:
            return False
        now = _now().isoformat()
        execution = {
            "id": record_id,
            "pipeline_id": pipeline_id,
            "pipeline_name": pipeline_name or pipeline_id,
            "pipeline_revision": revision,
            "vault_id": vault_id,
            "status": status,
            "status_message": status_message,
            "task_id": None,
            "source_worker_id": self.identity,
            "content": None,
            "number_of_items": None,
            "error": error,
            "created_at": now,
            "created_by": self.identity,
            "updated_at": now,
            "started_at": None,
            "completed_at": now,
            "executor_outputs": {},
            "events": [],
            **extra,
        }
        try:
            self._container(self.settings.COSMOS_DB_CONTAINER_VAULT_EXECUTIONS).create_item(execution)
            return True
        except CosmosResourceExistsError:
            return False
        except Exception as e:
            logger.error(f"{self.name} error creating vault execution record: {e}")
            return False
    
    def _window_id(self, prefix: str, pipeline_id: str, interval: int, suffix: str = "") -> str:
        """Deterministic record id per polling interval, so all source processes write at most one."""
        window = int(time.time() // max(1, int(interval)))
        vault_id = self.pipeline_vaults.get(pipeline_id) or pipeline_id
        return f"{prefix}_{vault_id}_{suffix + '_' if suffix else ''}{window}"
    
    def _skip_marker(self, pipeline: Dict[str, Any]) -> str:
        """Identifies the pipeline state a skip applies to: the revision considered and the last update."""
        revision = pipeline.get("revision")
        if self.settings.PIPELINE_APPROVAL_REQUIRED and pipeline.get("approved_revision"):
            revision = pipeline.get("approved_revision")
        return f"revision {revision}, updated {pipeline.get('updated_at') or 'unknown'}"
    
    def _skip_record_id(self, vault_id: str, pipeline_id: str, reason: str, marker: str) -> str:
        digest = hashlib.sha256(f"{vault_id}|{reason}|{pipeline_id}|{marker}".encode("utf-8")).hexdigest()
        return f"skip_{digest[:40]}"
    
    def _record_skipped(self, pipeline: Dict[str, Any], error: PipelineNotRunnableError):
        """
        Record that a vault's pipeline was skipped.
        
        One record per vault and distinct skip condition (reason + pipeline revision and last update):
        the first check creates it, later checks update ``last_checked_at`` and increment
        ``occurrences`` with an ETag-conditional replace. A concurrent update may lose an increment.
        """
        pipeline_id = pipeline.get("id")
        vault_id = self.pipeline_vaults.get(pipeline_id)
        if not vault_id:
            return
        marker = self._skip_marker(pipeline)
        if error.detail:
            marker = f"{marker}; {error.detail}"
        record_id = self._skip_record_id(vault_id, pipeline_id, error.reason, marker)
        revision = pipeline.get("approved_revision") if self.settings.PIPELINE_APPROVAL_REQUIRED else pipeline.get("revision")
        status_message = f"Skipped: {error.message}"
        try:
            container = self._container(self.settings.COSMOS_DB_CONTAINER_VAULT_EXECUTIONS)
            for _ in range(3):
                try:
                    existing = container.read_item(item=record_id, partition_key=record_id)
                except CosmosResourceNotFoundError:
                    existing = None
                
                now = _now().isoformat()
                if existing is None:
                    if self._create_status_record(
                        record_id=record_id,
                        pipeline_id=pipeline_id,
                        pipeline_name=pipeline.get("name"),
                        status_message=status_message,
                        error=error.message,
                        revision=revision,
                        status="skipped",
                        skip_reason=error.reason,
                        skip_marker=marker,
                        occurrences=1,
                        last_checked_at=now,
                    ):
                        logger.info(f"{self.name} recorded skipped discovery for pipeline {pipeline_id}: {error.reason}")
                        return
                    continue  # created concurrently; update it instead
                
                existing.update({
                    "status": "skipped",
                    "status_message": status_message,
                    "error": error.message,
                    "occurrences": int(existing.get("occurrences") or 1) + 1,
                    "last_checked_at": now,
                    "updated_at": now,
                    "source_worker_id": self.identity,
                })
                try:
                    container.replace_item(
                        item=record_id,
                        body=existing,
                        etag=existing.get("_etag"),
                        match_condition=MatchConditions.IfNotModified,
                    )
                    return
                except CosmosResourceNotFoundError:
                    continue  # removed (TTL or vault deletion); create it again
                except CosmosHttpResponseError as e:
                    if e.status_code != 412:
                        raise
                    # updated concurrently by another worker; retry with the new ETag
            logger.debug(f"{self.name} skip record {record_id} kept changing; skipped this update")
        except Exception as e:
            logger.error(f"{self.name} error recording skipped discovery for pipeline {pipeline_id}: {e}")
    
    def _create_failed_execution_record(self, pipeline_id: str, pipeline_name: str, error_message: str,
                                        interval: Optional[int] = None, revision: Optional[int] = None):
        """Record a failed crawl (at most once per polling interval across all workers)."""
        interval = interval or self.pipeline_intervals.get(pipeline_id, self.settings.DEFAULT_POLLING_INTERVAL_SECONDS)
        self._create_status_record(
            record_id=self._window_id("crawlfail", pipeline_id, interval),
            pipeline_id=pipeline_id,
            pipeline_name=pipeline_name,
            status_message="Content discovery failed. View the error for details.",
            error=error_message,
            revision=revision,
        )
        
    def _mark_execution_failed(self, execution_id: str, error_message: str):
        """Mark an execution as failed in Cosmos DB"""
        try:
            container = self._container(self.settings.COSMOS_DB_CONTAINER_VAULT_EXECUTIONS)
            execution = container.read_item(item=execution_id, partition_key=execution_id)
            execution['status'] = 'failed'
            execution['status_message'] = "Execution failed. View error for details."
            execution['error'] = _truncate(error_message)
            execution['completed_at'] = _now().isoformat()
            execution['updated_at'] = _now().isoformat()
            container.upsert_item(body=execution)
            logger.debug(f"{self.name} marked execution {execution_id} as failed")
        except Exception as e:
            logger.error(f"{self.name} error marking execution as failed: {e}")
    
    # region checkpoints
    
    def _checkpoint_id(self, pipeline_id: str, executor_id: str) -> str:
        return f"{pipeline_id}_{executor_id}"
    
    def _get_checkpoint_document(self, pipeline_id: str, executor_id: str) -> Optional[Dict[str, Any]]:
        """The crawl checkpoint document, or None if the pipeline was never crawled completely."""
        checkpoint_id = self._checkpoint_id(pipeline_id, executor_id)
        try:
            return self._container(self.settings.COSMOS_DB_CONTAINER_CRAWL_CHECKPOINTS).read_item(
                item=checkpoint_id,
                partition_key=checkpoint_id
            )
        except CosmosResourceNotFoundError:
            logger.debug(f"{self.name} no checkpoint found for {pipeline_id}/{executor_id}")
            return None
    
    def _get_checkpoint(self, pipeline_id: str, executor_id: str) -> Optional[datetime]:
        """The last checkpoint timestamp for a pipeline's input executor, or None."""
        doc = self._get_checkpoint_document(pipeline_id, executor_id)
        return _parse_time(doc.get("checkpoint_timestamp")) if doc else None
    
    def _save_crawl_state(
        self,
        pipeline_id: str,
        executor_id: str,
        previous: Optional[Dict[str, Any]],
        crawl_start: datetime,
        new_checkpoint: datetime,
        boundary: Dict[str, datetime],
        status: str,
        items_queued: int,
        batches_queued: int,
        batches_failed: int,
        duplicates: int,
        error: Optional[str],
        revision: Optional[int],
    ):
        """
        Save the checkpoint and a summary of the last crawl.
        
        When the crawl completed and every batch was queued, ``checkpoint_timestamp`` advances to
        ``new_checkpoint`` (crawl start in whole seconds minus the overlap) and ``boundary_items`` holds the
        items queued with a last-modified time after it. Otherwise the previous checkpoint and boundary
        items are kept. Nothing is saved before the first complete crawl.
        """
        previous = previous or {}
        if status == CRAWL_COMPLETED:
            checkpoint_timestamp = new_checkpoint.isoformat()
            ordered = sorted(boundary.items(), key=lambda kv: kv[1], reverse=True)
            truncated = len(ordered) > MAX_BOUNDARY_ITEMS
            if truncated:
                logger.warning(
                    f"{self.name}: {len(ordered)} items were queued inside the checkpoint overlap window of "
                    f"{pipeline_id}/{executor_id}; remembering the newest {MAX_BOUNDARY_ITEMS}. The others may be "
                    "queued once more by the next crawl."
                )
            boundary_items = [key for key, _ in ordered[:MAX_BOUNDARY_ITEMS]]
            overlap = max(1, int(self.settings.CHECKPOINT_OVERLAP_SECONDS))
        else:
            checkpoint_timestamp = previous.get("checkpoint_timestamp")
            boundary_items = previous.get("boundary_items") or []
            truncated = bool(previous.get("boundary_items_truncated"))
            overlap = previous.get("checkpoint_overlap_seconds")
        if not checkpoint_timestamp:
            return
        
        checkpoint_doc = {
            "id": self._checkpoint_id(pipeline_id, executor_id),
            "pipeline_id": pipeline_id,
            "vault_id": self.pipeline_vaults.get(pipeline_id, None),
            "executor_id": executor_id,
            "checkpoint_timestamp": checkpoint_timestamp,
            "worker_id": self.identity,
            "pipeline_revision": revision,
            "last_crawl_started_at": crawl_start.isoformat(),
            "last_crawl_finished_at": _now().isoformat(),
            "last_crawl_status": status,
            "last_crawl_items_queued": items_queued,
            "last_crawl_batches_queued": batches_queued,
            "last_crawl_batches_failed": batches_failed,
            "last_crawl_duplicates_dropped": duplicates,
            "last_crawl_error": error,
            "boundary_items": boundary_items,
            "boundary_items_truncated": truncated,
        }
        if overlap is not None:
            checkpoint_doc["checkpoint_overlap_seconds"] = overlap
        try:
            self._container(self.settings.COSMOS_DB_CONTAINER_CRAWL_CHECKPOINTS).upsert_item(checkpoint_doc)
            logger.debug(f"{self.name} saved crawl state for {pipeline_id}/{executor_id} ({status})")
        except Exception as e:
            logger.error(f"{self.name} error saving checkpoint: {e}")
            logger.error(traceback.format_exc())
    
    # endregion
    
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals"""
        logger.info(f"{self.name} received signal {signum}")
        self.stop_event.set()
