"""Processing worker: approved revision (W1), placeholders (W2), retries (W3), timeout (W4) and
bounded batches with a visibility heartbeat (W5)."""
import asyncio
import json
import threading
import time

import pytest

from contentflow.models import Content, ContentIdentifier
from contentflow.pipeline import PipelineResult
from contentflow.pipeline._pipeline import PipelineStatus

from app.models import ContentProcessingTask
from app.queue_client import TaskQueueClient
from app.worker.processing_worker import ContentProcessingWorker
from fakes import FakeAzureQueue

EXECUTIONS = "vault_executions"

CURRENT_YAML = """
pipeline:
  name: invoices
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings: {blob_container_name: content}
    - id: save
      type: azure_blob_output
      settings:
        path_template: "draft/"
  execution_sequence: [discover, save]
"""

APPROVED_YAML = """
pipeline:
  name: invoices
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings: {blob_container_name: content}
    - id: save
      type: azure_blob_output
      settings:
        path_template: "runs/${execution.pipeline_id}/${execution.id}/"
  execution_sequence: [discover, save]
"""


class FakePipeline:
    def __init__(self, behaviour):
        self.behaviour = behaviour

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def execute(self, content):
        kind, value = self.behaviour if isinstance(self.behaviour, tuple) else (self.behaviour, None)
        if kind == "raise":
            raise RuntimeError("transient failure")
        if kind == "sleep":
            await asyncio.sleep(value)
        if kind == "block":
            time.sleep(value)
        if kind == "fail":
            return PipelineResult(pipeline_name="invoices", status=PipelineStatus.FAILED, content=content,
                                  error="executor save failed")
        if callable(kind):
            kind()
        return PipelineResult(pipeline_name="invoices", status=PipelineStatus.COMPLETED, content=content)


class Harness:
    def __init__(self, cosmos, settings, behaviour="complete", poison_queue=None):
        self.cosmos = cosmos
        self.azure_queue = FakeAzureQueue()
        self.poison = poison_queue
        self.queue = TaskQueueClient("https://storage.test.queue.core.windows.net", "work",
                                     client=self.azure_queue, poison_client=poison_queue)
        self.definitions = []
        self.documents = []
        self.resolvers = []
        self.behaviour = behaviour
        self.exit_codes = []
        self.worker = ContentProcessingWorker(0, settings, threading.Event(), pipeline_factory=self._factory)
        self.worker.cosmos_client = cosmos
        self.worker.queue_client = self.queue
        self.worker.cancel_grace_seconds = 0.3
        self.worker._exit_process = self.exit_codes.append
        cosmos.container("vaults").upsert_item({"id": "vault-1", "pipeline_id": "pipe-1", "enabled": True})
        self.set_pipeline()

    def _factory(self, definition, document, resolver):
        self.definitions.append(definition)
        self.documents.append(document)
        self.resolvers.append(resolver)
        return FakePipeline(self.behaviour)

    def set_pipeline(self, **overrides):
        doc = {"id": "pipe-1", "name": "invoices", "enabled": True, "yaml": CURRENT_YAML, "revision": 4,
               "approved_yaml": APPROVED_YAML, "approved_revision": 3}
        doc.update(overrides)
        self.cosmos.container("pipelines").upsert_item(doc)

    def enqueue(self, execution_id="exec_1", status="pending"):
        content = [Content(id=ContentIdentifier(canonical_id=f"{execution_id}/a.pdf", unique_id=f"{execution_id}-a",
                                                source_name="storagetest", source_type="azure_blob",
                                                container="content", path="a.pdf", filename="a.pdf"))]
        task = ContentProcessingTask(task_id=f"task_{execution_id}", pipeline_id="pipe-1", pipeline_name="invoices",
                                     execution_id=execution_id, vault_id="vault-1", content=content,
                                     executed_input_executor="discover")
        self.cosmos.container(EXECUTIONS).upsert_item({
            "id": execution_id, "pipeline_id": "pipe-1", "pipeline_name": "invoices", "vault_id": "vault-1",
            "status": status, "content": [], "attempts": 0,
        })
        self.queue.send_content_processing_task(task)

    def record(self, execution_id="exec_1"):
        return self.cosmos.container(EXECUTIONS).items[execution_id]

    def run_batch(self):
        return self.worker._process_batch()


def test_runs_approved_revision_with_execution_placeholders(cosmos, make_settings):
    h = Harness(cosmos, make_settings())
    h.enqueue()

    assert h.run_batch() == 1

    definition = h.definitions[0]
    assert [e["id"] for e in definition["executors"]] == ["save"]
    assert definition["execution_sequence"] == ["save"]
    assert definition["executors"][0]["settings"]["path_template"] == "runs/pipe-1/exec_1/"
    record = h.record()
    assert record["status"] == "completed"
    assert record["pipeline_revision"] == 3
    assert record["content"][0]["canonical_id"] == "exec_1/a.pdf"
    assert h.azure_queue.messages == {}


def test_other_pipelines_in_the_document_are_passed_for_sub_pipelines(cosmos, make_settings):
    h = Harness(cosmos, make_settings())
    h.set_pipeline(approved_yaml="""
pipelines:
  - name: invoices
    executors:
      - {id: discover, type: azure_blob_input_discovery}
      - {id: per_doc, type: subpipeline, settings: {pipeline_name: per_document}}
  - name: per_document
    executors:
      - {id: save, type: azure_blob_output, settings: {path_template: 'runs/${execution.id}/'}}
""")
    h.enqueue()

    h.run_batch()

    main, sub = h.documents[0]["pipelines"]
    assert [e["id"] for e in main["executors"]] == ["per_doc"]
    assert sub["executors"][0]["settings"]["path_template"] == "runs/exec_1/"
    assert h.definitions[0] is main


def test_runs_current_revision_when_approval_is_not_required(cosmos, make_settings):
    h = Harness(cosmos, make_settings(PIPELINE_APPROVAL_REQUIRED=False))
    h.enqueue()

    h.run_batch()

    assert h.definitions[0]["executors"][0]["settings"]["path_template"] == "draft/"
    assert h.record()["pipeline_revision"] == 4


@pytest.mark.parametrize("overrides, reason", [
    ({"approved_yaml": None, "approved_revision": None}, "no_approved_revision"),
    ({"enabled": False}, "pipeline_disabled"),
    ({"approved_yaml": APPROVED_YAML.replace("runs/", "${inputs.folder}/")}, "declares_input_parameters"),
])
def test_pipeline_that_may_not_run_is_skipped_and_message_removed(cosmos, make_settings, overrides, reason):
    h = Harness(cosmos, make_settings())
    h.set_pipeline(**overrides)
    h.enqueue()

    h.run_batch()

    record = h.record()
    assert h.definitions == []
    assert record["status"] == "skipped"
    assert record["status_message"].startswith("Skipped: ")
    assert record["skip_reason"] == reason
    assert h.azure_queue.messages == {}


def test_input_parameter_error_names_the_placeholder(cosmos, make_settings):
    h = Harness(cosmos, make_settings())
    h.set_pipeline(approved_yaml=APPROVED_YAML.replace("runs/", "${inputs.folder}/"))
    h.enqueue()

    h.run_batch()

    assert "${inputs.folder}" in h.record()["error"]


def test_pipeline_failure_is_final(cosmos, make_settings):
    h = Harness(cosmos, make_settings(), behaviour="fail")
    h.enqueue()

    h.run_batch()

    assert h.record()["status"] == "failed"
    assert h.record()["error"] == "executor save failed"
    assert h.azure_queue.messages == {}


def test_unexpected_errors_are_retried_then_moved_to_poison_queue(cosmos, make_settings):
    poison = FakeAzureQueue()
    h = Harness(cosmos, make_settings(MAX_TASK_RETRIES=1), behaviour="raise", poison_queue=poison)
    h.enqueue()

    h.run_batch()
    record = h.record()
    assert record["status"] == "pending"
    assert "RuntimeError: transient failure" in record["last_error"]
    assert "Attempt 1 of 2 failed" in record["status_message"]
    assert h.azure_queue.update_calls[-1]["visibility_timeout"] == 30  # back-off
    assert len(h.azure_queue.messages) == 1

    h.azure_queue.make_visible()
    h.run_batch()

    record = h.record()
    assert len(h.definitions) == 2
    assert record["status"] == "failed"
    assert record["status_message"] == "Failed after 2 attempt(s). View the error for details."
    assert h.azure_queue.messages == {}
    assert len(poison.messages) == 1
    moved = json.loads(next(iter(poison.messages.values()))["content"])
    assert moved["payload"]["execution_id"] == "exec_1"


def test_message_beyond_max_attempts_fails_without_running(cosmos, make_settings):
    h = Harness(cosmos, make_settings(MAX_TASK_RETRIES=0), poison_queue=FakeAzureQueue(exists=False))
    h.enqueue()
    # A previous attempt received the message and its process died
    list(h.azure_queue.receive_messages(max_messages=1, visibility_timeout=30))
    h.azure_queue.make_visible()

    h.run_batch()

    record = h.record()
    assert h.definitions == []
    assert record["status"] == "failed"
    assert record["error"].startswith("Abandoned after 1 attempt(s)")
    assert h.azure_queue.messages == {}  # no poison queue: deleted


def test_unparseable_message_is_dead_lettered(cosmos, make_settings):
    h = Harness(cosmos, make_settings())
    h.azure_queue.send_message("not json")

    h.run_batch()

    assert h.azure_queue.messages == {}


@pytest.mark.parametrize("status", ["completed", "skipped"])
def test_duplicate_message_for_finished_execution_is_deleted(cosmos, make_settings, status):
    h = Harness(cosmos, make_settings())
    h.enqueue(status=status)

    h.run_batch()

    assert h.definitions == []
    assert h.azure_queue.messages == {}


def test_timeout_cancels_pipeline_and_fails_execution(cosmos, make_settings):
    h = Harness(cosmos, make_settings(TASK_TIMEOUT_SECONDS=1), behaviour=("sleep", 30))
    h.enqueue()

    started = time.monotonic()
    h.run_batch()

    assert time.monotonic() - started < 5
    record = h.record()
    assert record["status"] == "failed"
    assert "TASK_TIMEOUT_SECONDS (1 s)" in record["error"]
    assert h.azure_queue.messages == {}
    assert h.exit_codes == []


def test_pipeline_that_ignores_cancellation_restarts_the_process(cosmos, make_settings):
    h = Harness(cosmos, make_settings(TASK_TIMEOUT_SECONDS=1), behaviour=("block", 3))
    h.enqueue()

    h.run_batch()

    assert h.record()["status"] == "failed"
    assert h.azure_queue.messages == {}
    assert h.exit_codes == [70]


def test_visibility_is_extended_while_processing(cosmos, make_settings):
    h = Harness(cosmos, make_settings(QUEUE_VISIBILITY_TIMEOUT_SECONDS=3), behaviour=("sleep", 2.5))
    h.enqueue()

    h.run_batch()

    renewals = [c for c in h.azure_queue.update_calls if c["visibility_timeout"] == 3]
    assert len(renewals) >= 1
    # The delete used the pop receipt returned by the last renewal
    assert h.azure_queue.messages == {}
    assert h.record()["status"] == "completed"


def test_receives_a_bounded_batch_and_releases_unstarted_messages_on_stop(cosmos, make_settings):
    h = Harness(cosmos, make_settings(QUEUE_MAX_MESSAGES=2))
    h.behaviour = h.worker.stop_event.set
    for execution_id in ("exec_1", "exec_2", "exec_3"):
        h.enqueue(execution_id)

    assert h.run_batch() == 2

    assert h.azure_queue.receive_calls[-1]["max_messages"] == 2
    assert h.record("exec_1")["status"] == "completed"
    assert h.record("exec_2")["status"] == "pending"
    # exec_2 was released immediately, exec_3 was never received
    assert len(h.azure_queue.messages) == 2
    assert h.azure_queue.visible_count() == 2


def test_shutdown_releases_in_flight_batch_without_consuming_an_attempt(cosmos, make_settings):
    h = Harness(cosmos, make_settings(SHUTDOWN_GRACE_SECONDS=0), behaviour=("sleep", 30))
    h.enqueue()
    threading.Timer(0.3, h.worker.stop_event.set).start()

    h.run_batch()

    record = h.record()
    assert record["status"] == "pending"
    assert record["shutdown_releases"] == 1
    assert h.azure_queue.visible_count() == 1
    message = next(iter(h.azure_queue.receive_messages(max_messages=1, visibility_timeout=30)))
    assert message.dequeue_count == 2
    assert h.worker._attempt_number(message, record) == 1


def _saved_pipeline(pipeline_id, **overrides):
    text = (
        "pipeline:\n  name: shared\n  executors:\n"
        "    - {id: write, type: azure_blob_output, settings: {path_template: 'shared/${execution.pipeline_id}/${execution.id}/'}}\n"
    )
    doc = {"id": pipeline_id, "name": "shared", "enabled": True, "yaml": text, "revision": 9,
           "approved_yaml": text, "approved_revision": 8}
    doc.update(overrides)
    return doc


WITH_SAVED_SUBPIPELINE = APPROVED_YAML.replace(
    "  execution_sequence: [discover, save]",
    "    - {id: per_doc, type: subpipeline, settings: {pipeline_id: shared-1, pipeline: shared}}\n"
    "  execution_sequence: [discover, save, per_doc]",
)


def test_saved_subpipeline_is_resolved_before_the_run(cosmos, make_settings):
    h = Harness(cosmos, make_settings())
    h.set_pipeline(approved_yaml=WITH_SAVED_SUBPIPELINE)
    cosmos.container("pipelines").upsert_item(_saved_pipeline("shared-1"))
    h.enqueue()

    h.run_batch()

    record = h.record()
    assert record["status"] == "completed"
    assert record["subpipeline_revisions"] == {"shared-1": 8}
    resolved = h.resolvers[0]({"pipeline_id": "shared-1", "pipeline": "shared"})
    assert resolved["name"] == "saved_shared-1"
    assert resolved["executors"][0]["settings"]["path_template"] == "shared/pipe-1/exec_1/"


def test_non_runnable_saved_subpipeline_skips_the_batch(cosmos, make_settings):
    h = Harness(cosmos, make_settings())
    h.set_pipeline(approved_yaml=WITH_SAVED_SUBPIPELINE)
    cosmos.container("pipelines").upsert_item(_saved_pipeline("shared-1", approved_yaml=None, approved_revision=None))
    h.enqueue()

    h.run_batch()

    record = h.record()
    assert h.definitions == []
    assert record["status"] == "skipped"
    assert record["skip_reason"] == "subpipeline_not_runnable"
    assert record["status_message"] == (
        "Skipped: Sub-pipeline step 'per_doc' references saved pipeline 'shared-1', which can't run: "
        "Pipeline 'shared' has no approved revision. An approver must approve a revision before the vault "
        "can process content (PIPELINE_APPROVAL_REQUIRED=true)."
    )
    assert h.azure_queue.messages == {}


def test_saved_subpipeline_using_an_undefined_named_subpipeline_skips_the_batch(cosmos, make_settings):
    h = Harness(cosmos, make_settings())
    h.set_pipeline(approved_yaml=WITH_SAVED_SUBPIPELINE)
    text = "pipeline:\n  name: shared\n  executors:\n    - {id: inner, type: subpipeline, settings: {pipeline: invoices}}\n"
    cosmos.container("pipelines").upsert_item(_saved_pipeline("shared-1", approved_yaml=text))
    h.enqueue()

    h.run_batch()

    record = h.record()
    assert h.definitions == []
    assert (record["status"], record["skip_reason"]) == ("skipped", "subpipeline_not_runnable")
    assert record["status_message"].startswith(
        "Skipped: Sub-pipeline step 'per_doc' references saved pipeline 'shared-1', which uses sub-pipelines "
        "it doesn't define (invoices)")
