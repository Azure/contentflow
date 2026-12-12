"""Tests for executor setting handling fixes (lists, whitespace, JSON settings, defaults, temp files)."""

import asyncio
import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from contentflow.executors import ExecutorRegistry, ParallelExecutor
from contentflow.executors.executor_config import ExecutorInstanceConfig
from contentflow.models import Content, ContentIdentifier
from contentflow.utils.settings_parsing import parse_json_setting, parse_list_setting

REGISTRY = ExecutorRegistry.load_default_catalog()
AI_SETTINGS = {"endpoint": "https://example.openai.azure.com/", "deployment_name": "gpt-test"}


def _create(executor_type: str, **settings):
    """Create an executor through the catalog, as the pipeline factory does."""
    return REGISTRY.create_executor_instance(
        executor_type, ExecutorInstanceConfig(id=f"t_{executor_type}", type=executor_type, settings=settings)
    )


def _item(name: str = "item", **data) -> Content:
    return Content(id=ContentIdentifier(canonical_id=name, unique_id=name, path=name, filename=name), data=data)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value, kwargs, expected",
    [
        (["a", " b "], {}, ["a", "b"]),
        ("a, b,,c", {}, ["a", "b", "c"]),
        ('["x", "y"]', {}, ["x", "y"]),
        ("\\n\\n,\\n,. , ,", {"strip": False, "unescape": True, "keep_empty": True}, ["\n\n", "\n", ". ", " ", ""]),
        ("a\\,b,c", {"unescape": True}, ["a,b", "c"]),
        (None, {}, None),
        ("", {}, None),
    ],
)
def test_parse_list_setting(value, kwargs, expected):
    assert parse_list_setting(value, **kwargs) == expected


def test_parse_json_setting():
    assert parse_json_setting('{"a": "b"}') == {"a": "b"}
    assert parse_json_setting({"a": "b"}) == {"a": "b"}
    assert parse_json_setting("None") is None
    with pytest.raises(ValueError):
        parse_json_setting("{not json")


# ---------------------------------------------------------------------------
# L7: list settings accept YAML lists and comma-separated text
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("pii_types", [["email", "ssn"], "email, ssn"])
def test_pii_types_list_or_text(pii_types):
    executor = _create("pii_detector", pii_types=pii_types, **AI_SETTINGS)
    assert "Detect the following types of PII in the text: email, ssn." in executor.instructions


def test_pii_types_catalog_default_is_a_list():
    executor = _create("pii_detector", **AI_SETTINGS)
    assert "name, email, phone, ssn, credit_card, address" in executor.instructions


@pytest.mark.parametrize("entity_types", [["person", "product"], "person,product"])
def test_entity_types_list_or_text(entity_types):
    executor = _create("entity_extractor", entity_types=entity_types, custom_entities=["sku"], **AI_SETTINGS)
    assert "following types of entities from the text: person, product." in executor.instructions
    assert "custom entities: sku." in executor.instructions


async def test_table_row_splitter_parent_fields_and_tab_delimiter():
    executor = _create(
        "table_row_splitter", table_field="table", table_format="csv", csv_delimiter="\\t",
        preserve_parent_data=True, parent_data_fields=["source", "batch"],
    )
    rows = await executor.process_input(
        _item("t.csv", table="name\tqty\nbolt\t3\n", source="erp", batch="7", other="x"), ctx=None
    )
    assert len(rows) == 1
    assert rows[0].data["source"] == "erp" and rows[0].data["batch"] == "7"
    assert "other" not in rows[0].data


def test_blob_output_metadata_fields():
    executor = _create("azure_blob_output", storage_account_name="acct", container_name="c",
                       metadata_fields="title, id.filename")
    metadata = executor._extract_metadata(_item("doc.pdf", title="Report"))
    assert metadata["title"] == "Report"
    assert metadata["id_filename"] == "doc.pdf"


def test_chunker_default_separators_and_text_form():
    assert _create("recursive_text_chunker").separators == ["\n\n", "\n", ". ", " ", ""]
    assert _create("recursive_text_chunker", separators="\\n\\n,\\n").separators == ["\n\n", "\n"]
    assert _create("recursive_text_chunker", separators=["\n\n", ". "]).separators == ["\n\n", ". "]


def test_blob_discovery_file_extensions_with_spaces():
    executor = _create("azure_blob_input_discovery", blob_storage_account="acct", blob_container_name="c",
                       file_extensions=".PDF, docx")
    assert executor.file_extensions == [".pdf", ".docx"]


def test_field_selector_fields_list_or_json():
    assert _create("field_selector", fields=["text", "meta.*"]).fields == ["text", "meta.*"]
    assert _create("field_selector", fields='["text"]').fields == ["text"]


# ---------------------------------------------------------------------------
# L8: whitespace and escape handling for separators
# ---------------------------------------------------------------------------

def test_separator_settings_keep_whitespace_and_escapes():
    assert _create("pdf_extractor", page_separator="\n").page_separator == "\n"
    assert _create("pdf_extractor", page_separator="\\n---\\n").page_separator == "\n---\n"
    assert _create("word_extractor").paragraph_separator == "\n"
    # Other settings are still trimmed
    assert _create("pdf_extractor", output_field="  pdf  ").output_field == "pdf"


# ---------------------------------------------------------------------------
# L5: continue_on_error in ParallelExecutor
# ---------------------------------------------------------------------------

class _FlakyExecutor(ParallelExecutor):
    async def process_content_item(self, content):
        if content.data.get("fail"):
            raise RuntimeError(f"bad {content.id.canonical_id}")
        content.data["done"] = True
        return content


async def test_continue_on_error_keeps_failed_items_and_processes_others():
    executor = _FlakyExecutor(id="flaky", settings={"fail_pipeline_on_error": False, "continue_on_error": True,
                                                   "max_concurrent": 1})
    items = [_item("a", fail=True), _item("b")]
    result = await executor.process_input(items, ctx=None)
    assert [i.get_status() for i in result] == ["failed", "completed"]
    assert result[1].data["done"] is True


async def test_continue_on_error_false_stops_after_first_failure():
    executor = _FlakyExecutor(id="flaky", settings={"fail_pipeline_on_error": False, "continue_on_error": False,
                                                   "max_concurrent": 1})
    items = [_item("a", fail=True), _item("b")]
    with pytest.raises(RuntimeError):
        await executor.process_input(items, ctx=None)
    assert "done" not in items[1].data
    assert items[1].executor_logs[-1].status == "failed"


async def test_fail_pipeline_on_error_processes_all_items_before_failing():
    executor = _FlakyExecutor(id="flaky", settings={"max_concurrent": 1})  # defaults: fail + continue
    items = [_item("a", fail=True), _item("b")]
    with pytest.raises(RuntimeError):
        await executor.process_input(items, ctx=None)
    assert items[1].data["done"] is True


# ---------------------------------------------------------------------------
# L9-L14: executor-specific fixes
# ---------------------------------------------------------------------------

def test_cosmos_lookup_field_mappings_from_json_text():
    executor = _create("cosmos_db_lookup", cosmos_endpoint="https://x.documents.azure.com:443/",
                       cosmos_database="db", cosmos_container="c", query_template="SELECT * FROM c WHERE c.sku = @sku",
                       field_mappings='{"@sku": "product.sku"}')
    assert executor.field_mappings == {"@sku": "product.sku"}
    assert executor._build_query_parameters(_item(product={"sku": "A1"})) == [{"name": "@sku", "value": "A1"}]


def test_language_detector_parses_json():
    executor = _create("language_detector", **AI_SETTINGS)
    assert executor.parse_response_as_json is True


def test_document_intelligence_key_auth_passes_api_key():
    executor = _create("azure_document_intelligence_extractor", doc_intelligence_endpoint="https://di.example.com/",
                       doc_intelligence_credential_type="azure_key_credential",
                       doc_intelligence_credential_key="secret-value")
    assert executor.doc_intelligence_connector.api_key == "secret-value"


def test_content_understanding_subscription_key_alias_and_defaults():
    executor = _create("azure_content_understanding_extractor", content_understanding_endpoint="https://cu.example.com/",
                       content_understanding_credential_type="subscription_key",
                       content_understanding_subscription_key="secret-value")
    assert executor.content_understanding_connector.credential_type == "azure_key_credential"
    assert executor.output_field == "content_understanding_result"
    assert executor.content_understanding_timeout == 180


@pytest.mark.parametrize("mappings", [{"id.unique_id": "id"}, '{"id.unique_id": "id"}'])
def test_ai_search_mappings_accept_mapping_or_json(mappings):
    executor = _create("ai_search_index_output", ai_search_account="s", ai_search_index="i",
                       content_to_index_mappings=mappings)
    assert executor.content_to_index_mappings == {"id.unique_id": "id"}


def test_ai_search_mappings_required():
    with pytest.raises(ValueError, match="content_to_index_mappings"):
        _create("ai_search_index_output", ai_search_account="s", ai_search_index="i")


@pytest.mark.parametrize("action", ["merge", "delete", "upload"])
async def test_ai_search_index_action_is_sent(action):
    from contentflow.connectors.ai_search_connector import AISearchConnector

    connector = AISearchConnector("s", {"account_name": "s", "credential_type": "azure_key_credential",
                                        "api_key": "k", "api_version": "v", "index_name": "i"})
    response = MagicMock(status=200, text=AsyncMock(return_value=""), json=AsyncMock(return_value={}))
    post = MagicMock()
    post.return_value.__aenter__ = AsyncMock(return_value=response)
    post.return_value.__aexit__ = AsyncMock(return_value=False)
    connector._session = MagicMock(post=post)
    await connector.index_documents([{"id": "1"}], action=action)
    assert post.call_args.kwargs["json"]["value"][0]["@search.action"] == action


async def test_field_mapper_default_copy_mode_keeps_source():
    executor = _create("field_mapper", mappings={"a": "b"})
    item = await executor.process_content_item(_item(a=1))
    assert item.data == {"a": 1, "b": 1}


def test_translator_include_source():
    executor = _create("content_translator", target_language="fr", include_source=True, **AI_SETTINGS)
    assert executor.include_source is True


# ---------------------------------------------------------------------------
# L15: web_scraper render_js and link patterns
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("render_js, expects_idle_wait", [(True, True), (False, False)])
async def test_web_scraper_render_js(render_js, expects_idle_wait):
    executor = _create("web_scraper", start_urls="https://example.com", render_js=render_js)
    page = MagicMock()
    page.goto = AsyncMock()
    page.wait_for_load_state = AsyncMock()
    page.title = AsyncMock(return_value="t")
    page.content = AsyncMock(return_value="<html></html>")
    page.close = AsyncMock()
    page.query_selector = AsyncMock(return_value=None)
    page.query_selector_all = AsyncMock(return_value=[])
    page.evaluate = AsyncMock(return_value=[])
    page.inner_text = AsyncMock(return_value="")
    context = MagicMock(new_page=AsyncMock(return_value=page))
    await executor._scrape_page(context, "https://example.com", 0)
    assert page.goto.call_args.kwargs["wait_until"] == "domcontentloaded"
    assert page.wait_for_load_state.called is expects_idle_wait


def test_web_scraper_link_patterns_without_wildcard_match_exactly():
    executor = _create("web_scraper", start_urls=["https://example.com"],
                       link_patterns="https://example.com/docs/*, https://example.com/about")
    matches = lambda url: any(p.match(url) for p in executor.link_regex_patterns)  # noqa: E731
    assert matches("https://example.com/docs/a") and matches("https://example.com/about")
    assert not matches("https://example.com/about/team")


# ---------------------------------------------------------------------------
# L17: temp files under the system temp dir, deleted when the run ends
# ---------------------------------------------------------------------------

async def test_retriever_temp_files_default_location_and_cleanup(tmp_path):
    source = tmp_path / "doc.txt"
    source.write_text("hello")
    executor = _create("content_retriever")
    assert executor.temp_folder == os.path.join(tempfile.gettempdir(), "contentflow")
    item = Content(id=ContentIdentifier(canonical_id="doc", unique_id="doc", source_name="local",
                                        source_type="local_file", path=str(source), filename="doc.txt"))
    item = await executor.process_content_item(item)
    temp_path = Path(item.data["temp_file_path"])
    assert temp_path.read_text() == "hello"
    await executor.cleanup()
    assert not temp_path.exists()


async def test_pipeline_run_cleans_up_temp_files(tmp_path):
    from contentflow.pipeline import PipelineExecutor

    source = tmp_path / "doc.txt"
    source.write_text("hello")
    definition = {"name": "p", "executors": [{"id": "get", "type": "content_retriever",
                                              "settings": {"temp_folder": str(tmp_path / "tmp")}}],
                  "execution_sequence": ["get"]}
    item = Content(id=ContentIdentifier(canonical_id="doc", unique_id="doc", source_name="local",
                                        source_type="local_file", path=str(source), filename="doc.txt"))
    async with PipelineExecutor.from_pipeline_definition_dict(definition) as pipeline:
        result = await pipeline.execute([item])
    assert result.status.value == "completed"
    assert not Path(result.content[0].data["temp_file_path"]).exists()


# ---------------------------------------------------------------------------
# L18/L19: every module imports; catalog placeholders and defaults
# ---------------------------------------------------------------------------

def test_all_library_modules_import():
    import importlib
    import pkgutil

    import contentflow

    failures = []
    for module in pkgutil.walk_packages(contentflow.__path__, "contentflow."):
        try:
            importlib.import_module(module.name)
        except Exception as e:  # noqa: BLE001
            failures.append(f"{module.name}: {e}")
    assert failures == []


def test_catalog_condition_placeholders_are_valid_and_polling_default_unset():
    import yaml

    from contentflow.executors.executor_registry import DEFAULT_CATALOG_PATH
    from contentflow.utils.secure_condition_evaluator import validate_condition

    catalog = yaml.safe_load(Path(DEFAULT_CATALOG_PATH).read_text())["executor_catalog"]
    for entry in catalog:
        placeholder = ((entry.get("settings_schema") or {}).get("condition") or {}).get("placeholder") or ""
        if "example:" in placeholder:
            assert validate_condition(placeholder.split("example:", 1)[1].strip()) == [], entry["id"]
    polling = REGISTRY.get_executor_config("azure_blob_input_discovery").settings_schema["polling_interval_seconds"]
    assert polling.default is None
