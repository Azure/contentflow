"""Durable execution runner tests (report F-01, F-06, F-11, F-15 and Appendix B evidence)."""

import asyncio
import json
import time

import pytest
from azure.core.exceptions import ResourceExistsError

from app.models import ExecutionStatus, Pipeline
from app.services.execution_runner import ExecutionRunner
from app.services.pipeline_execution_service import PipelineExecutionService
from app.services.result_artifacts import ResultArtifactWriter
from tests.fakes import EchoPipeline, FakeArtifactWriter, FakeCosmos, FakeEvent

PIPELINE_YAML = """
pipeline:
  name: echo
  executors:
    - id: echo
      type: pass_through
      settings:
        label: "${inputs.label}"
        output_prefix: "runs/${execution.id}/"
  execution_sequence: [echo]
"""


@pytest.fixture
def cosmos():
    return FakeCosmos()


@pytest.fixture
def store(cosmos):
    return PipelineExecutionService(cosmos)


def _content(path):
    return {"id": {"canonical_id": path, "unique_id": path, "source_name": "request", "source_type": "azure_blob",
                   "container": "content", "path": path, "filename": path, "metadata": {}}, "data": {}}


async def _accept(store, label="x", paths=("a.pdf",), oid="op-1", max_attempts=3, timeout=None):
    pipeline = Pipeline(id="echo", name="echo", yaml=PIPELINE_YAML)
    inputs = {"content": [_content(p) for p in paths], "parameters": {"label": label}}
    execution, _ = await store.create_execution(pipeline, PIPELINE_YAML, 1, inputs, {"object_id": oid},
                                                max_attempts=max_attempts, timeout_seconds=timeout)
    return execution.id


def _runner(store, owner="replica-1", factory=None, writer=None, **kwargs):
    kwargs.setdefault("lease_seconds", 30)
    return ExecutionRunner(store, artifact_writer=writer if writer is not None else FakeArtifactWriter(),
                           pipeline_factory=factory or (lambda definition, resolver: EchoPipeline(definition)),
                           owner_id=owner, poll_interval=0.01, **kwargs)


async def _wait(cosmos, execution_id, statuses, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        doc = cosmos.data["pipeline_executions"][execution_id]
        if doc["status"] in statuses:
            return doc
        await asyncio.sleep(0.01)
    raise AssertionError(f"{execution_id} still {doc['status']}")


async def test_concurrent_runs_with_different_inputs_are_distinct_and_attributed(cosmos, store):
    writer = FakeArtifactWriter()
    runner = _runner(store, writer=writer, concurrency=2,
                     factory=lambda d, r: EchoPipeline(d, delay=0.05))
    run_a = await _accept(store, label="applicant-A", paths=["a/doc1.pdf"], oid="caller-A")
    run_b = await _accept(store, label="applicant-B", paths=["b/doc1.pdf", "b/doc2.pdf"], oid="caller-B")
    runner.start()
    try:
        doc_a = await _wait(cosmos, run_a, {"completed"})
        doc_b = await _wait(cosmos, run_b, {"completed"})
    finally:
        await runner.stop()

    for doc, execution_id, label, paths, caller in (
        (doc_a, run_a, "applicant-A", ["a/doc1.pdf"], "caller-A"),
        (doc_b, run_b, "applicant-B", ["b/doc1.pdf", "b/doc2.pdf"], "caller-B"),
    ):
        items = doc["outputs"]["content"]
        assert [i["id"]["canonical_id"] for i in items] == paths
        assert {i["data"]["label"] for i in items} == {label}
        assert {i["data"]["output_prefix"] for i in items} == {f"runs/{execution_id}/"}
        assert doc["created_by"] == caller
        assert doc["lease_owner"] is None and doc["lease_expires_at"] is None
        assert doc["attempts"] == 1
        artifact = doc["result_artifact"]
        assert artifact["blob_path"] == f"executions/{execution_id}/result.json"
        payload = json.loads(writer.blobs[artifact["blob_path"]])
        assert payload["execution_id"] == execution_id
        assert [i["id"]["canonical_id"] for i in payload["content"]] == paths
        assert doc["executor_outputs"]["echo"]["status"] == "completed"
        assert [e["event_type"] for e in doc["events"]][:3] == ["execution_started", "executor_invoked", "executor_completed"]


async def test_real_contentflow_workflow_receives_request_content(cosmos, store):
    pass_through = PIPELINE_YAML.replace('label: "${inputs.label}"', 'label: "${inputs.label}"\n        debug_mode: false')
    pipeline = Pipeline(id="real", name="echo", yaml=pass_through)
    inputs = {"content": [_content("inbox/one.pdf"), _content("inbox/two.pdf")], "parameters": {"label": "x"}}
    execution, _ = await store.create_execution(pipeline, pass_through, 1, inputs, {"object_id": "op"})
    runner = ExecutionRunner(store, artifact_writer=FakeArtifactWriter(), owner_id="real", poll_interval=0.01)
    runner.start()
    try:
        doc = await _wait(cosmos, execution.id, {"completed", "failed"}, timeout=30)
    finally:
        await runner.stop()
    assert doc["status"] == "completed", doc.get("error")
    assert [i["id"]["canonical_id"] for i in doc["outputs"]["content"]] == ["inbox/one.pdf", "inbox/two.pdf"]


async def test_expired_lease_is_recovered_by_another_replica(cosmos, store):
    execution_id = await _accept(store)
    # A replica claims the job and then dies without renewing its lease
    assert await store.claim(execution_id, "dead-replica", 1, time.time() - 120, attempts=1)

    runner = _runner(store, owner="replica-2")
    assert await runner.poll_once() == 1
    doc = await _wait(cosmos, execution_id, {"completed"})
    await runner.stop()

    assert doc["attempts"] == 2
    recovered = [e for e in doc["events"] if e["event_type"] == "execution_recovered"]
    assert recovered and recovered[0]["data"]["previous_owner"] == "dead-replica"


async def test_live_lease_is_not_taken_over(cosmos, store):
    execution_id = await _accept(store)
    assert await store.claim(execution_id, "healthy-replica", 60, time.time(), attempts=1)
    assert await _runner(store, owner="replica-2").poll_once() == 0
    assert cosmos.data["pipeline_executions"][execution_id]["lease_owner"] == "healthy-replica"


async def test_execution_is_failed_after_max_attempts(cosmos, store):
    execution_id = await _accept(store, max_attempts=1)
    assert await store.claim(execution_id, "dead-replica", 1, time.time() - 120, attempts=1)
    await _runner(store, owner="replica-2").poll_once()
    doc = cosmos.data["pipeline_executions"][execution_id]
    assert doc["status"] == "failed" and "abandoned after 1 attempts" in doc["error"]


async def test_cancellation_requested_on_another_replica_stops_execution(cosmos, store):
    execution_id = await _accept(store)
    runner = _runner(store, lease_seconds=3, factory=lambda d, r: EchoPipeline(d, delay=30))
    runner.start()
    try:
        await _wait(cosmos, execution_id, {"running"})
        # The cancel request is handled by an API replica that does not own the job
        assert await store.request_cancel(execution_id, "op-1") == "cancelling"
        doc = await _wait(cosmos, execution_id, {"cancelled"}, timeout=5)
    finally:
        await runner.stop()
    assert doc["error"] == "Cancelled by request" and doc["cancel_requested_by"] == "op-1"


async def test_graceful_shutdown_returns_work_to_the_queue(cosmos, store):
    execution_id = await _accept(store)
    draining = _runner(store, owner="old-revision", drain_seconds=0.1, factory=lambda d, r: EchoPipeline(d, delay=30))
    draining.start()
    await _wait(cosmos, execution_id, {"running"})
    await draining.stop()

    doc = cosmos.data["pipeline_executions"][execution_id]
    assert doc["status"] == "pending" and doc["lease_owner"] is None and doc["attempts"] == 0

    successor = _runner(store, owner="new-revision")
    await successor.poll_once()
    doc = await _wait(cosmos, execution_id, {"completed"})
    await successor.stop()
    assert doc["attempts"] == 1
    lifecycle = [(e["event_type"], e["data"]["owner"]) for e in doc["events"] if e["event_type"].startswith("execution_")]
    assert lifecycle == [("execution_started", "old-revision"), ("execution_released", "old-revision"),
                         ("execution_started", "new-revision")]


async def test_stale_owner_cannot_write_after_losing_its_lease(cosmos, store):
    execution_id = await _accept(store)
    assert await store.claim(execution_id, "replica-1", 1, time.time() - 120, attempts=1)
    assert await store.claim(execution_id, "replica-2", 60, time.time(), attempts=2)

    assert await store.finalize(execution_id, "replica-1", ExecutionStatus.COMPLETED) is False
    assert await store.append_event(execution_id, "replica-1", {"event_type": "x"}) is False
    assert await store.renew_lease(execution_id, "replica-1", 60, time.time()) is None
    doc = cosmos.data["pipeline_executions"][execution_id]
    assert doc["status"] == "running" and doc["lease_owner"] == "replica-2"


async def test_orphaned_legacy_running_record_is_reconciled(cosmos, store):
    cosmos.data.setdefault("pipeline_executions", {})["exec_legacy"] = {
        "id": "exec_legacy", "pipeline_id": "p", "pipeline_name": "p", "status": "running", "_ts": 0,
    }
    await _runner(store).poll_once()
    doc = cosmos.data["pipeline_executions"]["exec_legacy"]
    assert doc["status"] == "failed" and "earlier API version" in doc["error"]


async def test_workflow_failure_marks_execution_failed(cosmos, store):
    execution_id = await _accept(store)
    runner = _runner(store, factory=lambda d, r: EchoPipeline(d, fail=True))
    await runner.poll_once()
    doc = await _wait(cosmos, execution_id, {"failed"})
    await runner.stop()
    assert "boom" in doc["error"] and doc["result_artifact"] is None


async def test_timeout_marks_execution_failed(cosmos, store):
    execution_id = await _accept(store, timeout=0.2)
    runner = _runner(store, factory=lambda d, r: EchoPipeline(d, delay=5))
    await runner.poll_once()
    doc = await _wait(cosmos, execution_id, {"failed"})
    await runner.stop()
    assert "timed out" in doc["error"]


async def test_event_data_is_bounded_and_errors_redacted(cosmos, store):
    class NoisyPipeline(EchoPipeline):
        async def execute_stream(self, content):
            yield FakeEvent("executor_completed", "noisy", data={"blob": "x" * 50_000})
            yield FakeEvent("failed", None, error="Upload failed: AccountKey=c2VjcmV0 sig=abc&x")

    execution_id = await _accept(store)
    runner = _runner(store, factory=lambda d, r: NoisyPipeline(d), event_max_bytes=1024)
    await runner.poll_once()
    doc = await _wait(cosmos, execution_id, {"failed"})
    await runner.stop()
    assert doc["events"][1]["data"]["truncated"] is True
    assert "c2VjcmV0" not in json.dumps(doc)


async def test_result_artifact_is_written_once_and_never_overwritten():
    class Blob:
        store: dict = {}

        def __init__(self, path):
            self.path = path
            self.url = f"https://acct.blob.core.windows.net/content/{path}"

        async def upload_blob(self, data, overwrite, content_settings, metadata):
            assert overwrite is False
            if self.path in Blob.store:
                raise ResourceExistsError("exists")
            Blob.store[self.path] = (data, metadata)
            return {"etag": "0x1", "version_id": "v1"}

        async def get_blob_properties(self):
            data, metadata = Blob.store[self.path]
            return type("P", (), {"etag": "0x1", "version_id": "v1", "size": len(data), "metadata": metadata})()

    class Service:
        def get_blob_client(self, container, path):
            return Blob(path)

        async def close(self):
            pass

    writer = ResultArtifactWriter("acct", "content", service_client=Service())
    first = await writer.write("exec_1", b'{"result": 1}')
    replay = await writer.write("exec_1", b'{"result": 2}')
    assert first["blob_path"] == "executions/exec_1/result.json" and first["reused"] is False
    assert replay["reused"] is True and replay["sha256"] == first["sha256"]
    assert Blob.store["executions/exec_1/result.json"][0] == b'{"result": 1}'


async def test_pipelines_list_format_is_supported(cosmos, store):
    listed = PIPELINE_YAML.replace("pipeline:\n  name: echo", "pipelines:\n- name: other\n  executors: [{id: x, type: pass_through}]\n- name: echo")
    listed = "\n".join(("  " + line[2:]) if line.startswith("    ") else line for line in listed.splitlines())
    pipeline = Pipeline(id="echo", name="echo", yaml=listed)
    execution, _ = await store.create_execution(pipeline, listed, 1, {"content": [_content("a.pdf")], "parameters": {"label": "L"}}, {"object_id": "op"})
    runner = _runner(store)
    await runner.poll_once()
    doc = await _wait(cosmos, execution.id, {"completed"})
    await runner.stop()
    assert doc["outputs"]["content"][0]["data"]["label"] == "L"


# region sibling pipelines and saved-pipeline references (contract 10) with the real library

SAVED_YAML = """
pipeline:
  name: shared-tagging
  executors:
    - id: tag
      type: field_mapper
      settings:
        mappings: '{"kind": "saved_${execution.id}"}'
  execution_sequence: [tag]
"""

DOCUMENT_YAML = """
pipelines:
  - name: helper
    executors:
      - id: helper_tag
        type: field_mapper
        settings:
          mappings: '{"kind": "sibling_${inputs.suffix}"}'
    execution_sequence: [helper_tag]
  - name: main
    executors:
      - id: use_sibling
        type: subpipeline
        settings:
          pipeline: helper
      - id: use_saved
        type: subpipeline
        settings:
          pipeline: Shared tagging
          pipeline_id: shared_1
    execution_sequence: [use_sibling, use_saved]
"""


async def test_real_workflow_runs_sibling_and_frozen_saved_pipelines(cosmos, store):
    from app.services.execution_runner import _default_pipeline_factory

    pipeline = Pipeline(id="main_1", name="main", yaml=DOCUMENT_YAML)
    item = {**_content("inbox/one.pdf"), "data": {"kind": "invoice"}}
    execution, _ = await store.create_execution(
        pipeline, DOCUMENT_YAML, 1, {"content": [item], "parameters": {"suffix": "s"}}, {"object_id": "op"},
        subpipeline_snapshots={"shared_1": {"name": "shared-tagging", "revision": 3, "yaml": SAVED_YAML}})
    built = []

    def factory(definition, resolver):
        built.append(definition)
        return _default_pipeline_factory(definition, resolver)

    runner = ExecutionRunner(store, artifact_writer=FakeArtifactWriter(), pipeline_factory=factory,
                             owner_id="real", poll_interval=0.01)
    runner.start()
    try:
        doc = await _wait(cosmos, execution.id, {"completed", "failed"}, timeout=30)
    finally:
        await runner.stop()

    assert doc["status"] == "completed", doc.get("error")
    assert set(built[0]) == {"pipeline", "pipelines"}
    assert built[0]["pipeline"]["name"] == "main" and [p["name"] for p in built[0]["pipelines"]] == ["helper"]
    data = doc["outputs"]["content"][0]["data"]
    assert data["sibling_s"] == "invoice"
    assert data[f"saved_{execution.id}"] == "invoice"

# endregion
