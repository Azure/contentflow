"""Source worker: approved revision and skip records (W1), placeholders (W2), crawl bookkeeping,
checkpoints and locks (W6)."""
import asyncio
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from contentflow.executors import InputExecutor
from contentflow.models import Content, ContentIdentifier

from app.queue_client import TaskQueueClient
from app.worker.source_worker import InputSourceWorker
from fakes import FakeAzureQueue

EXECUTIONS = "vault_executions"
CHECKPOINTS = "vault_crawl_checkpoints"
LOCKS = "vault_exec_locks"
CHECKPOINT_ID = "pipe-1_discover"
LOCK_ID = "pipeline_pipe-1_lock"


def _yaml(prefix: str) -> str:
    return f"""
pipeline:
  name: invoices
  executors:
    - id: discover
      type: fake_input
      settings:
        prefix: "{prefix}"
        polling_interval_seconds: 600
    - id: save
      type: writer
"""


def _items(*names):
    return [Content(id=ContentIdentifier(canonical_id=n, unique_id=n, source_name="storagetest",
                                         source_type="azure_blob", container="content", path=n, filename=n))
            for n in names]


class FakeInput(InputExecutor):
    plan: list = []

    async def crawl(self, checkpoint_timestamp=None):
        self.checkpoint_timestamp = checkpoint_timestamp
        for step in self.plan:
            if isinstance(step, Exception):
                raise step
            if callable(step):
                step()
                continue
            yield step, True
        yield None, False

    async def process_input(self, input, ctx):
        return input


class FakeBlobInput(InputExecutor):
    """Lists a fake container like azure_blob_input_discovery: whole-second last_modified, strict
    ``last_modified <= checkpoint`` filter, and an upload hook that runs right after the listing."""
    store: list = []
    after_listing = None

    async def crawl(self, checkpoint_timestamp=None):
        self.checkpoint_timestamp = checkpoint_timestamp
        listed = [b for b in self.store if checkpoint_timestamp is None or b["last_modified"] > checkpoint_timestamp]
        if self.after_listing:
            self.after_listing()
        if listed:
            yield [Content(id=ContentIdentifier(
                canonical_id=f"https://storagetest.blob.core.windows.net/content/{b['name']}", unique_id=b["name"],
                source_name="storagetest", source_type="azure_blob", container="content", path=b["name"],
                filename=b["name"], metadata={"last_modified": b["last_modified"], "size": b.get("size", 1)}))
                for b in listed], True
        yield None, False

    async def process_input(self, input, ctx):
        return input


class FakeRegistry:
    def __init__(self, plan, blob_store=None):
        self.plan = plan
        self.blob_store = blob_store
        self.after_listing = None
        self.created = []

    def get_executor_info(self, executor_type):
        if executor_type == "fake_input":
            return SimpleNamespace(category="input")
        return SimpleNamespace(category="output")

    def create_executor_instance(self, executor_id, instance_config):
        if self.blob_store is not None:
            executor = FakeBlobInput(id=instance_config.id, settings=instance_config.settings)
            executor.store, executor.after_listing = self.blob_store, self.after_listing
            self.created.append(executor)
            return executor
        executor = FakeInput(id=instance_config.id, settings=instance_config.settings)
        executor.plan = self.plan
        self.created.append(executor)
        return executor


def make_worker(cosmos, settings, plan=(), azure_queue=None, worker_id=0):
    worker = InputSourceWorker(worker_id, settings, threading.Event())
    worker.cosmos_client = cosmos
    worker.queue_client = TaskQueueClient("https://storage.test.queue.core.windows.net", "work",
                                          client=azure_queue or FakeAzureQueue())
    worker.executor_registry = FakeRegistry(list(plan))
    return worker


def seed(cosmos, **pipeline_overrides):
    cosmos.container("vaults").upsert_item({"id": "vault-1", "pipeline_id": "pipe-1", "enabled": True})
    doc = {"id": "pipe-1", "name": "invoices", "enabled": True, "yaml": _yaml("draft/"), "revision": 5,
           "approved_yaml": _yaml("approved/${execution.pipeline_id}/"), "approved_revision": 4}
    doc.update(pipeline_overrides)
    cosmos.container("pipelines").upsert_item(doc)


def run_once(worker):
    worker._refresh_pipeline_schedule()
    asyncio.run(worker._process_ready_pipelines())


def records(cosmos):
    return list(cosmos.container(EXECUTIONS).items.values())


def checkpoint(cosmos):
    return cosmos.container(CHECKPOINTS).items.get(CHECKPOINT_ID)


def seed_old_checkpoint(cosmos):
    old = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    cosmos.container(CHECKPOINTS).upsert_item({
        "id": CHECKPOINT_ID, "pipeline_id": "pipe-1", "vault_id": "vault-1", "executor_id": "discover",
        "checkpoint_timestamp": old, "worker_id": "earlier", "checkpoint_overlap_seconds": 5,
        "boundary_items": ["kept-from-previous-crawl"],
    })
    return old


def test_crawl_queues_each_batch_and_writes_no_crawl_finished_record(cosmos, make_settings):
    seed(cosmos)
    queue = FakeAzureQueue()
    worker = make_worker(cosmos, make_settings(), plan=[_items("a", "b"), [], _items("c")], azure_queue=queue)

    run_once(worker)

    batch_records = records(cosmos)
    assert sorted(r["number_of_items"] for r in batch_records) == [1, 2]
    assert all(r["status"] == "pending" and r["pipeline_revision"] == 4 for r in batch_records)
    assert not any("No content discovered" in (r.get("status_message") or "") for r in batch_records)
    assert len(queue.messages) == 2
    state = checkpoint(cosmos)
    assert state["last_crawl_status"] == "completed"
    started = datetime.fromisoformat(state["last_crawl_started_at"])
    assert state["checkpoint_timestamp"] == (started.replace(microsecond=0) - timedelta(seconds=5)).isoformat()
    assert (state["last_crawl_batches_queued"], state["last_crawl_items_queued"]) == (2, 3)
    assert cosmos.container(LOCKS).items == {}


def test_empty_crawl_writes_no_record_and_advances_checkpoint(cosmos, make_settings):
    seed(cosmos)
    old = seed_old_checkpoint(cosmos)
    worker = make_worker(cosmos, make_settings())

    run_once(worker)

    assert records(cosmos) == []
    assert checkpoint(cosmos)["checkpoint_timestamp"] > old
    assert worker.executor_registry.created[0].checkpoint_timestamp.isoformat() == old


def test_crawl_uses_approved_revision_and_fills_execution_placeholders(cosmos, make_settings):
    seed(cosmos)
    worker = make_worker(cosmos, make_settings(), plan=[_items("a")])

    run_once(worker)

    executor = worker.executor_registry.created[0]
    assert executor.settings["prefix"] == "approved/pipe-1/"
    assert worker.pipeline_intervals["pipe-1"] == 600


def test_crawl_uses_current_revision_when_approval_not_required(cosmos, make_settings):
    seed(cosmos)
    worker = make_worker(cosmos, make_settings(PIPELINE_APPROVAL_REQUIRED=False), plan=[_items("a")])

    run_once(worker)

    assert worker.executor_registry.created[0].settings["prefix"] == "draft/"
    assert records(cosmos)[0]["pipeline_revision"] == 5


def test_unapproved_pipeline_keeps_one_skip_record_that_counts_checks(cosmos, make_settings):
    seed(cosmos, approved_yaml=None, approved_revision=None, updated_at="2026-12-01T10:00:00+00:00")
    settings = make_settings()
    workers = [make_worker(cosmos, settings, plan=[_items("a")], worker_id=i) for i in range(2)]

    for worker in workers:
        run_once(worker)
        worker.pipeline_schedule["pipe-1"] = datetime.now(timezone.utc)  # due again: next polling interval
        run_once(worker)

    skipped = records(cosmos)
    assert len(skipped) == 1
    record = skipped[0]
    assert record["status"] == "skipped"
    assert record["status_message"].startswith("Skipped: Pipeline 'invoices' has no approved revision")
    assert record["skip_reason"] == "no_approved_revision"
    assert record["vault_id"] == "vault-1"
    assert record["occurrences"] == 4
    assert record["last_checked_at"] >= record["created_at"]
    assert all(w.executor_registry.created == [] for w in workers)


def test_new_skip_condition_starts_a_new_record(cosmos, make_settings):
    seed(cosmos, approved_yaml=None, approved_revision=None, updated_at="2026-12-01T10:00:00+00:00")
    run_once(make_worker(cosmos, make_settings()))
    # A new revision is saved but still not approved
    seed(cosmos, approved_yaml=None, approved_revision=None, revision=6, updated_at="2026-12-02T10:00:00+00:00")
    run_once(make_worker(cosmos, make_settings(), worker_id=1))
    # The revision is approved, then the pipeline is disabled
    seed(cosmos, revision=6, approved_revision=6, enabled=False, updated_at="2026-12-03T10:00:00+00:00")
    run_once(make_worker(cosmos, make_settings(), worker_id=2))

    found = sorted((r["skip_reason"], r["skip_marker"], r["occurrences"]) for r in records(cosmos))
    assert found == [
        ("no_approved_revision", "revision 5, updated 2026-12-01T10:00:00+00:00", 1),
        ("no_approved_revision", "revision 6, updated 2026-12-02T10:00:00+00:00", 1),
        ("pipeline_disabled", "revision 6, updated 2026-12-03T10:00:00+00:00", 1),
    ]


def test_concurrent_skip_record_update_is_retried(cosmos, make_settings):
    seed(cosmos, approved_yaml=None, approved_revision=None)
    run_once(make_worker(cosmos, make_settings()))
    container = cosmos.container(EXECUTIONS)
    record_id = next(iter(container.items))
    original_replace = container.replace_item
    calls = []

    def replace_after_concurrent_write(item, body, **kwargs):
        if not calls:
            # Another worker updates the record between this worker's read and replace
            container.items[item]["_etag"] = "changed-by-another-worker"
        calls.append(item)
        return original_replace(item=item, body=body, **kwargs)

    container.replace_item = replace_after_concurrent_write

    run_once(make_worker(cosmos, make_settings(), worker_id=1))

    assert len(calls) == 2
    assert container.items[record_id]["occurrences"] == 2


def test_disabled_pipeline_and_input_parameters_are_skipped(cosmos, make_settings):
    seed(cosmos, enabled=False)
    run_once(make_worker(cosmos, make_settings()))
    seed(cosmos, approved_yaml=_yaml("${inputs.folder}/"))
    run_once(make_worker(cosmos, make_settings(), worker_id=1))

    found = sorted((r["status"], r["skip_reason"]) for r in records(cosmos))
    assert found == [("skipped", "declares_input_parameters"), ("skipped", "pipeline_disabled")]


def test_interrupted_crawl_keeps_the_checkpoint(cosmos, make_settings):
    seed(cosmos)
    old = seed_old_checkpoint(cosmos)
    worker = make_worker(cosmos, make_settings())
    worker.executor_registry.plan = [_items("a"), worker.stop_event.set, _items("b"), _items("c")]

    run_once(worker)

    assert len(records(cosmos)) == 2
    state = checkpoint(cosmos)
    assert state["checkpoint_timestamp"] == old
    assert state["last_crawl_status"] == "interrupted"


def test_failed_crawl_records_failure_and_keeps_the_checkpoint(cosmos, make_settings):
    seed(cosmos)
    old = seed_old_checkpoint(cosmos)
    worker = make_worker(cosmos, make_settings(), plan=[_items("a"), RuntimeError("listing failed")])

    run_once(worker)

    statuses = sorted((r["status"], r.get("status_message")) for r in records(cosmos))
    assert statuses[0] == ("failed", "Content discovery failed. View the error for details.")
    assert statuses[1][0] == "pending"
    state = checkpoint(cosmos)
    assert state["checkpoint_timestamp"] == old
    assert state["boundary_items"] == ["kept-from-previous-crawl"]
    assert state["last_crawl_status"] == "failed"
    assert "listing failed" in state["last_crawl_error"]


def test_batch_that_cannot_be_queued_keeps_the_checkpoint(cosmos, make_settings):
    seed(cosmos)
    old = seed_old_checkpoint(cosmos)
    queue = FakeAzureQueue()
    queue.fail_send = True
    worker = make_worker(cosmos, make_settings(), plan=[_items("a")], azure_queue=queue)

    run_once(worker)

    assert records(cosmos)[0]["status"] == "failed"
    assert checkpoint(cosmos)["checkpoint_timestamp"] == old
    assert checkpoint(cosmos)["last_crawl_status"] == "incomplete"


def test_recent_crawl_by_another_worker_is_not_repeated(cosmos, make_settings):
    seed(cosmos)
    settings = make_settings()
    first = make_worker(cosmos, settings, plan=[_items("a")])
    second = make_worker(cosmos, settings, plan=[_items("a")], worker_id=1)

    run_once(first)
    run_once(second)

    assert len(first.executor_registry.created) == 1
    assert second.executor_registry.created == []
    crawled_at = datetime.fromisoformat(checkpoint(cosmos)["last_crawl_started_at"])
    assert second.pipeline_schedule["pipe-1"] == crawled_at + timedelta(seconds=600)


def test_lock_is_exclusive_owned_and_expires_by_ttl_field(cosmos, make_settings):
    seed(cosmos)
    settings = make_settings(LOCK_TTL_SECONDS=120)
    a, b = make_worker(cosmos, settings), make_worker(cosmos, settings, worker_id=1)
    a._refresh_pipeline_schedule()

    lock = a._acquire_lock("pipe-1")
    assert lock is not None
    assert cosmos.container(LOCKS).items[LOCK_ID]["ttl"] == 120
    assert b._acquire_lock("pipe-1") is None

    b._release_lock(lock)  # not b's lock
    assert LOCK_ID in cosmos.container(LOCKS).items
    a._release_lock(lock)
    assert cosmos.container(LOCKS).items == {}


def test_stale_lock_is_taken_over_by_exactly_one_worker(cosmos, make_settings):
    seed(cosmos)
    settings = make_settings(LOCK_TTL_SECONDS=60)
    a, b, c = (make_worker(cosmos, settings, worker_id=i) for i in range(3))
    stale = a._acquire_lock("pipe-1")
    cosmos.container(LOCKS).items[LOCK_ID]["_ts"] = time.time() - 61  # not renewed for longer than the TTL

    taken = b._acquire_lock("pipe-1")
    assert taken is not None
    assert c._acquire_lock("pipe-1") is None
    assert cosmos.container(LOCKS).items[LOCK_ID]["owner_id"] == b.owner_id

    assert a._renew_lock(stale, force=True) is False
    a._release_lock(stale)
    assert cosmos.container(LOCKS).items[LOCK_ID]["owner_id"] == b.owner_id


def test_crawl_stops_when_the_lock_is_lost(cosmos, make_settings):
    seed(cosmos)
    old = seed_old_checkpoint(cosmos)
    worker = make_worker(cosmos, make_settings(LOCK_TTL_SECONDS=3))

    def steal_lock():
        cosmos.container(LOCKS).items[LOCK_ID]["owner_id"] = "someone-else"
        time.sleep(1.1)  # past a third of the TTL, so the worker checks the lock

    worker.executor_registry.plan = [_items("a"), steal_lock, _items("b")]

    run_once(worker)

    assert len(records(cosmos)) == 1
    assert checkpoint(cosmos)["checkpoint_timestamp"] == old
    assert checkpoint(cosmos)["last_crawl_status"] == "interrupted"
    assert LOCK_ID in cosmos.container(LOCKS).items  # the new owner's lock is left alone


def test_discovery_waits_while_a_saved_subpipeline_cannot_run(cosmos, make_settings):
    parent = _yaml("approved/") + "    - {id: per_doc, type: subpipeline, settings: {pipeline_id: shared-1}}\n"
    seed(cosmos, approved_yaml=parent)
    cosmos.container("pipelines").upsert_item({"id": "shared-1", "name": "shared", "enabled": False,
                                               "yaml": _yaml("x/"), "revision": 2,
                                               "approved_yaml": _yaml("x/"), "approved_revision": 2})
    worker = make_worker(cosmos, make_settings(), plan=[_items("a")])

    run_once(worker)

    assert worker.executor_registry.created == []
    assert checkpoint(cosmos) is None
    record = records(cosmos)[0]
    assert (record["status"], record["skip_reason"]) == ("skipped", "subpipeline_not_runnable")
    assert "saved pipeline 'shared-1', which can't run: Pipeline 'shared' is disabled" in record["status_message"]



# region checkpoint overlap (exactly once across the crawl-start second)

class Clock:
    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float):
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch):
    c = Clock(datetime(2026, 12, 11, 19, 34, 34, 419000, tzinfo=timezone.utc))
    monkeypatch.setattr("app.worker.source_worker._now", c)
    return c


def blob_worker(cosmos, settings, store, queue):
    worker = make_worker(cosmos, settings, azure_queue=queue)
    worker.executor_registry = FakeRegistry([], blob_store=store)
    return worker


def queued_names(queue):
    names = []
    for record in queue.messages.values():
        payload = json.loads(record["content"])["payload"]
        names += [c["id"]["path"] for c in payload["content"]]
    return sorted(names)


def whole_second(moment):
    return moment.replace(microsecond=0)


def test_blob_committed_after_the_listing_in_the_crawl_start_second_is_queued_once(cosmos, make_settings, clock):
    seed(cosmos)
    store, queue = [], FakeAzureQueue()
    worker = blob_worker(cosmos, make_settings(), store, queue)

    def upload_once():
        if not store:  # committed a few hundred ms after the first listing; Last-Modified has 1 s resolution
            store.append({"name": "late.pdf", "last_modified": whole_second(clock.now)})

    worker.executor_registry.after_listing = upload_once

    run_once(worker)
    assert queued_names(queue) == []
    assert checkpoint(cosmos)["checkpoint_timestamp"] == "2026-12-11T19:34:29+00:00"

    for _ in range(3):
        clock.advance(601)
        run_once(worker)

    assert queued_names(queue) == ["late.pdf"]
    assert len(records(cosmos)) == 1


def test_item_queued_inside_the_overlap_window_is_not_queued_again(cosmos, make_settings, clock):
    seed(cosmos)
    store = [{"name": "a.pdf", "last_modified": whole_second(clock.now) - timedelta(seconds=2)}]
    queue = FakeAzureQueue()
    worker = blob_worker(cosmos, make_settings(), store, queue)

    run_once(worker)
    assert queued_names(queue) == ["a.pdf"]
    assert len(checkpoint(cosmos)["boundary_items"]) == 1

    clock.advance(601)
    run_once(worker)  # the executor returns a.pdf again (inside the overlap); it is dropped
    state = checkpoint(cosmos)
    assert queued_names(queue) == ["a.pdf"]
    assert state["last_crawl_duplicates_dropped"] == 1
    assert state["boundary_items"] == []

    # A new version of the blob is a different item
    clock.advance(601)
    store[0] = {"name": "a.pdf", "last_modified": whole_second(clock.now) - timedelta(seconds=1)}
    run_once(worker)
    assert queued_names(queue) == ["a.pdf", "a.pdf"]


def test_dropped_items_still_inside_the_new_window_stay_remembered(cosmos, make_settings, clock):
    seed(cosmos)
    # Last-Modified ahead of the worker clock (clock skew), so the item stays inside the next window too
    store = [{"name": "ahead.pdf", "last_modified": whole_second(clock.now) + timedelta(seconds=603)}]
    queue = FakeAzureQueue()
    worker = blob_worker(cosmos, make_settings(), store, queue)

    for _ in range(3):
        run_once(worker)
        clock.advance(601)

    assert queued_names(queue) == ["ahead.pdf"]


def test_remembered_items_are_bounded(cosmos, make_settings, clock, monkeypatch, caplog):
    monkeypatch.setattr("app.worker.source_worker.MAX_BOUNDARY_ITEMS", 3)
    seed(cosmos)
    base = whole_second(clock.now)
    store = [{"name": f"f{i}.pdf", "last_modified": base - timedelta(seconds=i)} for i in range(5)]
    queue = FakeAzureQueue()
    worker = blob_worker(cosmos, make_settings(), store, queue)

    with caplog.at_level(logging.WARNING, logger="contentflow.worker.source_worker"):
        run_once(worker)

    state = checkpoint(cosmos)
    assert len(state["boundary_items"]) == 3 and state["boundary_items_truncated"] is True
    assert "remembering the newest 3" in caplog.text

    clock.advance(601)
    run_once(worker)  # only the two oldest (forgotten) items are queued again
    assert queued_names(queue) == sorted([f"f{i}.pdf" for i in range(5)] + ["f3.pdf", "f4.pdf"])


def test_checkpoint_from_an_earlier_worker_version_gets_the_overlap(cosmos, make_settings, clock):
    seed(cosmos)
    raw_start = clock.now
    cosmos.container(CHECKPOINTS).upsert_item({
        "id": CHECKPOINT_ID, "pipeline_id": "pipe-1", "vault_id": "vault-1", "executor_id": "discover",
        "checkpoint_timestamp": raw_start.isoformat(), "worker_id": "earlier-version",
    })
    store = [{"name": "lost.pdf", "last_modified": whole_second(raw_start)}]
    queue = FakeAzureQueue()
    worker = blob_worker(cosmos, make_settings(), store, queue)
    clock.advance(601)

    run_once(worker)

    assert queued_names(queue) == ["lost.pdf"]
    assert checkpoint(cosmos)["checkpoint_overlap_seconds"] == 5

# endregion
