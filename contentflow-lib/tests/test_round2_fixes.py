"""Tests for: row splitter pass-through, global blob sorting, embeddings retries and token refresh,
Content Understanding resource defaults opt-in, and ${execution.*} placeholders in library runs."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import openai
import pytest

from contentflow.executors import ExecutorRegistry
from contentflow.executors.executor_config import ExecutorInstanceConfig
from contentflow.models import Content, ContentIdentifier
from contentflow.pipeline import PipelineExecutor

REGISTRY = ExecutorRegistry.load_default_catalog()


def _create(executor_type: str, **settings):
    return REGISTRY.create_executor_instance(
        executor_type, ExecutorInstanceConfig(id=f"t_{executor_type}", type=executor_type, settings=settings)
    )


def _item(name: str = "item", **data) -> Content:
    return Content(id=ContentIdentifier(canonical_id=name, unique_id=name), data=data)


# ---------------------------------------------------------------------------
# table_row_splitter: items without the table pass through
# ---------------------------------------------------------------------------

async def test_row_splitter_passes_items_without_the_table_through():
    executor = _create("table_row_splitter", table_field="table", table_format="list_of_dicts")
    result = await executor.process_input([_item("with", table=[{"a": 1}, {"a": 2}]), _item("without", text="x")], None)
    assert [item.id.canonical_id for item in result][-1] == "without"
    assert len(result) == 3
    passed = result[-1]
    assert passed.data == {"text": "x"}
    assert passed.executor_logs[-1].status == "skipped"


# ---------------------------------------------------------------------------
# azure_blob_input_discovery: sorting across listing pages
# ---------------------------------------------------------------------------

def _blob(name, size, minutes):
    return {"name": name, "size": size, "content_type": "application/pdf", "metadata": {},
            "last_modified": datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=minutes)}


PAGES = [
    [_blob("a.pdf", 30, 5), _blob("b.pdf", 10, 1), _blob("c.txt", 99, 9)],
    [_blob("d.pdf", 50, 3), _blob("e.pdf", 20, 7)],
]


async def _crawl(**settings):
    executor = _create("azure_blob_input_discovery", blob_storage_account="acct", blob_container_name="c",
                       file_extensions=".pdf", **settings)

    async def list_blobs(**kwargs):
        for page in PAGES:
            yield list(page)

    executor.blob_connector = MagicMock(initialize=AsyncMock(), list_blobs=list_blobs)
    batches = []
    async for batch, has_more in executor.crawl():
        if batch is None and has_more is False:
            break
        batches.append([item.id.filename for item in batch])
    return batches


async def test_discovery_sorts_across_pages_and_applies_max_results_after_sorting():
    batches = await _crawl(sort_by="size", sort_ascending=False, max_results=3, batch_size=2)
    assert batches == [["d.pdf", "a.pdf"], ["e.pdf"]]
    batches = await _crawl(sort_by="last_modified", sort_ascending=True, batch_size=10)
    assert batches == [["b.pdf", "d.pdf", "a.pdf", "e.pdf"]]


async def test_discovery_by_name_streams_in_batches():
    assert await _crawl(sort_by="name", batch_size=2) == [["a.pdf", "b.pdf"], ["d.pdf", "e.pdf"]]
    assert await _crawl(sort_by="name", batch_size=2, max_results=3) == [["a.pdf", "b.pdf"], ["d.pdf"]]


# ---------------------------------------------------------------------------
# azure_openai_embeddings: refreshing token provider and bounded retries
# ---------------------------------------------------------------------------

def _status_error(status, headers=None):
    request = httpx.Request("POST", "https://example.openai.azure.com/")
    response = httpx.Response(status, headers=headers or {}, request=request)
    cls = openai.RateLimitError if status == 429 else openai.APIStatusError
    return cls("error", response=response, body=None)


def _embedder(**settings):
    return _create("azure_openai_embeddings", endpoint="https://example.openai.azure.com/",
                   deployment_name="emb", input_field="text", output_field="embedding", **settings)


def test_embeddings_use_a_refreshing_token_provider():
    executor = _embedder()
    assert executor.client._azure_ad_token_provider is not None
    assert executor.client._azure_ad_token is None
    assert executor.client.max_retries == 0


async def test_embeddings_retry_throttling_honouring_retry_after(monkeypatch):
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr("asyncio.sleep", fake_sleep)
    executor = _embedder(max_retries=3, retry_backoff_seconds=1)
    ok = MagicMock(data=[MagicMock(embedding=[0.1, 0.2])])
    executor.client = MagicMock()
    executor.client.embeddings.create = AsyncMock(side_effect=[
        _status_error(429, {"retry-after": "7"}), _status_error(503), ok])
    item = await executor.process_content_item(_item(text="hello"))
    assert item.data["embedding"] == [0.1, 0.2]
    assert sleeps == [7.0, 2.0]


async def test_embeddings_do_not_retry_client_errors_and_stop_after_max_retries(monkeypatch):
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    executor = _embedder(max_retries=2)
    executor.client = MagicMock()
    executor.client.embeddings.create = AsyncMock(side_effect=_status_error(400))
    with pytest.raises(openai.APIStatusError):
        await executor.process_content_item(_item(text="hello"))
    assert executor.client.embeddings.create.await_count == 1

    executor.client.embeddings.create = AsyncMock(side_effect=_status_error(429, {"retry-after": "500"}))
    with pytest.raises(openai.RateLimitError):
        await executor.process_content_item(_item(text="hello"))
    assert executor.client.embeddings.create.await_count == 3


# ---------------------------------------------------------------------------
# Content Understanding: resource defaults only on opt-in
# ---------------------------------------------------------------------------

def _cu_connector(tmp_path, **settings):
    from contentflow.connectors.content_understanding_connector import ContentUnderstandingConnector

    connector = ContentUnderstandingConnector("cu", dict({
        "endpoint": "https://cu.example.com", "credential_type": "azure_key_credential", "subscription_key": "k",
        "default_model_deployments": {"prebuilt-analyzer-completion": "gpt"}}, **settings))
    session = MagicMock()
    response = MagicMock(ok=True, headers={"operation-location": "https://cu.example.com/op"},
                         json=AsyncMock(return_value={"id": "op", "status": "Running"}))
    session.post.return_value.__aenter__ = AsyncMock(return_value=response)
    session.post.return_value.__aexit__ = AsyncMock(return_value=False)
    session.patch.return_value.__aenter__ = AsyncMock(return_value=response)
    session.patch.return_value.__aexit__ = AsyncMock(return_value=False)
    connector.poll_result = AsyncMock(return_value={"status": "Succeeded"})
    document = tmp_path / "doc.pdf"
    document.write_bytes(b"%PDF")
    return connector, session, document


async def test_content_understanding_sends_models_per_request_without_changing_the_resource(tmp_path, monkeypatch):
    connector, session, document = _cu_connector(tmp_path)
    monkeypatch.setattr("aiohttp.ClientSession", lambda **kwargs: session)
    await connector.initialize()
    await connector.analyze_document_binary(str(document), "prebuilt-documentSearch")
    session.patch.assert_not_called()
    call = session.post.call_args
    assert call.kwargs["url"].endswith("prebuilt-documentSearch:analyze?api-version=2025-11-01")
    body = call.kwargs["json"]
    assert body["modelDeployments"] == {"prebuilt-analyzer-completion": "gpt"}
    assert body["inputs"][0]["mimeType"] == "application/pdf" and body["inputs"][0]["data"] == "JVBERg=="


async def test_content_understanding_updates_resource_defaults_only_on_opt_in(tmp_path, monkeypatch):
    connector, session, document = _cu_connector(tmp_path, update_resource_defaults=True)
    monkeypatch.setattr("aiohttp.ClientSession", lambda **kwargs: session)
    await connector.initialize()
    session.patch.assert_called_once()
    await connector.analyze_document_binary(str(document))
    assert ":analyzeBinary" in session.post.call_args.kwargs["url"]


def test_content_understanding_executor_passes_the_opt_in():
    executor = _create("azure_content_understanding_extractor", content_understanding_endpoint="https://cu.example.com/")
    assert executor.content_understanding_connector.update_resource_defaults is False
    executor = _create("azure_content_understanding_extractor", content_understanding_endpoint="https://cu.example.com/",
                       update_resource_defaults=True)
    assert executor.content_understanding_connector.update_resource_defaults is True


# ---------------------------------------------------------------------------
# ${execution.*} placeholders in library runs
# ---------------------------------------------------------------------------

PLACEHOLDER_PIPELINE = {
    "name": "placeholders",
    "executors": [{"id": "tag", "type": "field_mapper", "settings": {
        "source_id_mappings": {"run": "${execution.id}", "pipeline": "${execution.pipeline_id}/{id.filename}"}}}],
}


async def test_library_runs_fill_execution_placeholders_per_run():
    async with PipelineExecutor.from_pipeline_definition_dict(json.loads(json.dumps(PLACEHOLDER_PIPELINE))) as pipeline:
        first = await pipeline.execute([Content(id=ContentIdentifier(canonical_id="a", unique_id="a", filename="a.pdf"))])
        first_id = pipeline.execution_id
        second = await pipeline.execute([Content(id=ContentIdentifier(canonical_id="b", unique_id="b", filename="b.pdf"))])
    assert first.content[0].data["run"] == first_id
    assert first.content[0].data["pipeline"] == "placeholders/a.pdf"
    assert second.content[0].data["run"] == pipeline.execution_id != first_id


async def test_explicit_execution_id_and_already_filled_values_are_kept():
    async with PipelineExecutor.from_pipeline_definition_dict(
            json.loads(json.dumps(PLACEHOLDER_PIPELINE)), execution_id="exec-1") as pipeline:
        result = await pipeline.execute([_item("a")])
    assert result.content[0].data["run"] == "exec-1"

    filled = json.loads(json.dumps(PLACEHOLDER_PIPELINE).replace("${execution.id}", "api-exec-9"))
    async with PipelineExecutor.from_pipeline_definition_dict(filled) as pipeline:
        result = await pipeline.execute([_item("a")])
    assert result.content[0].data["run"] == "api-exec-9"
