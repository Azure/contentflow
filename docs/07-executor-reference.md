# Executor reference

Executors are the building blocks of every ContentFlow pipeline: each one reads fields from content items, does one job (discover, extract, analyse, transform, write) and passes the items on. This reference explains how executors behave at runtime, how their settings are resolved and secured, which executor to choose for a scenario, and links to one page per category with every setting, the fields each executor reads and writes, RBAC prerequisites and verified YAML examples.

**Contents**

- [How executors work](#how-executors-work)
- [The Content model](#the-content-model)
- [How data flows between steps](#how-data-flows-between-steps)
- [Common settings](#common-settings)
- [Error handling and retries](#error-handling-and-retries)
- [How settings are resolved](#how-settings-are-resolved)
- [Reading the settings tables](#reading-the-settings-tables)
- [Executor catalog](#executor-catalog)
- [Choosing executors](#choosing-executors)
- [Authentication and credentials](#authentication-and-credentials)
- [Executors outside the catalog](#executors-outside-the-catalog)
- [Known issues and limitations](#known-issues-and-limitations)

Category pages: [Input](executors/input.md) · [Extraction](executors/extraction.md) · [AI analysis](executors/ai-analysis.md) · [Transformation](executors/transformation.md) · [Output](executors/output.md) · [Control flow and pipelines](executors/control-flow-and-pipelines.md) · [Document sets](executors/document-sets.md)

Related: [Pipeline authoring](06-pipeline-authoring.md) (YAML, edges, routing) · [Custom executors](08-custom-executors.md) · [Solution scenarios](15-solution-scenarios.md) · [Security](04-security.md)

## How executors work

An executor is a Python class in [`contentflow-lib/contentflow/executors`](../contentflow-lib/contentflow/executors) registered in [`executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml). The catalog entry gives the executor its **type id** (what you write in `type:`), display name, category, module and class, and a settings schema that drives validation and the web UI's property forms. The API serves the catalog at `GET /api/executors` (synchronised into Cosmos DB at API start-up when an entry's `version` changes), and the pipeline runtime reads the YAML file directly.

```mermaid
flowchart LR
    Y[Pipeline YAML<br/>executors + edges] --> F[PipelineFactory]
    C[executor_catalog.yaml] --> F
    F -->|validate settings, apply catalog defaults,<br/>import class, create instance| W[Agent Framework workflow]
    I[List of Content items] --> W
    W --> O[Content items + events]
```

Executors build on four base classes:

| Base class | Processing model | Executors |
|---|---|---|
| `BaseExecutor` | Receives the whole batch (one `Content` or a list) and returns a `Content` or a list. Applies `enabled`, `condition` and error handling around `process_input()`. | `pass_through`, `table_row_splitter`, `web_scraper`, `fan_in_aggregator`, `for_each_content`, `document_set_initializer`, `document_set_collector` |
| `ParallelExecutor` | Processes each item independently with `process_content_item()`, up to `max_concurrent` at a time, with a per-item `timeout_secs` and a log entry per item. | All extractors, retrievers, AI executors, chunker, field mapper/selector, GPT-RAG generator, Cosmos lookup, both output executors |
| `InputExecutor` | Adds `crawl()` with checkpoints so the worker can discover new content on a schedule. | `azure_blob_input_discovery` |
| `CrossDocumentExecutor` | Works on consolidated document-set items produced by `document_set_collector`. | `cross_document_comparison`, `cross_document_field_aggregator` |

Pipeline YAML references executors by type. Only three keys of an executor entry are read by the runtime — `id`, `type` and `settings`; `name`, `description` and `position` written by the visual builder are ignored. A minimal pipeline:

```yaml
pipeline:
  name: hello-contentflow
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
      settings:
        debug_mode: true
  execution_sequence: [retrieve, extract]
```

> [!IMPORTANT]
> `enabled`, `condition`, `fail_pipeline_on_error` and `debug_mode` must be placed **inside `settings`**. Some samples put `debug_mode:` next to `type:`; the runtime ignores it there. The full YAML model (single `pipeline:` or `pipelines:` list, `execution_sequence` versus `edges`, parallel and join edges) is described in [Pipeline authoring](06-pipeline-authoring.md).

## The Content model

Every executor consumes and produces `Content` items ([`models/_content.py`](../contentflow-lib/contentflow/models/_content.py)). An item has four parts:

| Part | Type | Purpose |
|---|---|---|
| `id` | `ContentIdentifier` | Where the item came from: `canonical_id` (stable, human-readable — for blobs the full URL), `unique_id` (stable hash used for keys and file names), `source_name`, `source_type` (`azure_blob`, `local_file`, `webpage`, `document_set`, …), `container`, `path`, `filename`, `metadata` (for blobs: `size`, `last_modified`, `content_type`, `blob_metadata`). |
| `data` | `dict` | The working payload. Each executor reads its inputs from and writes its outputs to named fields here (`temp_file_path`, `pdf_output`, `chunks`, `summary`, …). |
| `summary_data` | `dict` | Small status values and counters (`pages_processed`, `chunks_created`, `extraction_status`, `document_set_id`, `blob_output`, …). Cheap to display; also addressable in conditions and templates. |
| `executor_logs` | list of `ExecutorLogEntry` | Processing history: `executor_id`, `start_time`, `end_time`, `status` (`completed`, `failed`, …), `details`, `errors`. `Content.get_status()` returns `failed` if any entry failed, `completed` when all completed or skipped, otherwise `pending`. |

An item after retrieval, PDF extraction and chunking (abridged, from a local run):

```json
{
  "id": {
    "canonical_id": "https://<storage-account>.blob.core.windows.net/documents/reports/sample.pdf",
    "unique_id": "5c1f0d2e9a…",
    "source_name": "<storage-account>",
    "source_type": "azure_blob",
    "container": "documents",
    "path": "reports/sample.pdf",
    "filename": "sample.pdf",
    "metadata": { "size": 48213, "last_modified": "2025-05-02T09:14:11+00:00", "content_type": "application/pdf" }
  },
  "data": {
    "temp_file_path": "/tmp/contentflow/reports_sample.pdf",
    "pdf_output": { "text": "Lorem Ipsum Sample Document …", "pages": [{ "page_number": 1, "width": 612.0, "height": 792.0, "text": "…", "char_count": 1874 }] },
    "chunks": [{ "text": "Lorem Ipsum Sample Document …", "chunk_index": 0, "page_number": 1,
                 "metadata": { "char_count": 857, "word_count": 131, "split_level": 0, "separator_used": ".", "page_numbers": [1] } }]
  },
  "summary_data": { "pages_processed": 3, "images_extracted": 0, "extraction_status": "success",
                    "chunks_created": 5, "avg_chunk_size": 1002, "chunking_method": "recursive" },
  "executor_logs": [
    { "executor_id": "extract", "status": "completed", "errors": [] },
    { "executor_id": "chunk", "status": "completed", "errors": [] }
  ]
}
```

## How data flows between steps

- **Items accumulate fields.** Most executors add their output under their own `output_field` and leave everything else untouched, so later steps can read any earlier result with a dot path (`input_field: pdf_output.text`, `table_field: excel_output.tables`). Give each step a distinct `output_field` when you use the same executor type twice.
- **Some executors change the number of items.** Discovery and `web_scraper` create items; `table_row_splitter` turns each item into one item per row (1→N); `document_set_collector` turns a set into one item (N→1); `fan_in_aggregator` merges duplicates from parallel branches.
- **Batches.** A pipeline receives a list of items (from the API request, a worker batch or your code). Each step gets the list produced by the previous step; `ParallelExecutor` steps process its items concurrently.
- **Shared objects.** Inside one run, items are Python objects passed by reference. Parallel branches therefore modify the same items; use different output fields per branch.
- **Outputs and results.** Every step emits an `output` event with its result. The pipeline's result — what the API stores as the execution result — is the data of the **last** output event, normally the final step's output.
- **Local files.** Retrievers write files to the worker's or API replica's local disk (`temp_file_path`). That path is only meaningful inside the same run.

## Common settings

These settings exist on almost every executor (the generated tables on each category page list the catalog default for that executor):

| Setting | Type | Catalog default | Behaviour (verified in [`base.py`](../contentflow-lib/contentflow/executors/base.py) and [`pipeline_factory.py`](../contentflow-lib/contentflow/pipeline/pipeline_factory.py)) |
|---|---|---|---|
| `enabled` | boolean | `true` | `false` removes the executor when the pipeline is built, together with every edge to or from it. In an `execution_sequence` this **disconnects all later steps**: they never run and the run still completes with the output of the last connected step (verified). Disabling the first step fails the build. To skip a step, use `condition`, or remove it and reconnect the sequence. Inside `for_each_content` steps, `enabled` is ignored. |
| `condition` | string | `null` | Evaluated per item; items that do not match skip this step and pass through unchanged. For a list, matching items are processed and non-matching items are appended **after** them (order changes). See syntax below. |
| `fail_pipeline_on_error` | boolean | `true` (`false` for `for_each_content`) | Whether an error in this step fails the run or lets items continue. See [Error handling](#error-handling-and-retries). The code default (used only outside the catalog) is `false`. |
| `debug_mode` | boolean | `false` | Emits detailed `DEBUG` log lines from the executor (visible when the service log level is `DEBUG`). Some executors log text excerpts, such as the first 100 characters of AI prompts and responses — avoid in production with sensitive content. |

**Concurrency settings** (`ParallelExecutor` executors):

| Setting | Type | Catalog default | Behaviour |
|---|---|---|---|
| `max_concurrent` | integer | `3` (`5` for `cosmos_db_lookup` and `for_each_content`) | Items processed concurrently by this step within one run (an asyncio semaphore; `1` = sequential). Concurrency multiplies across concurrent runs and worker processes — size it to service quotas (Azure OpenAI tokens per minute, Document Intelligence transactions per second). |
| `timeout_secs` | integer | `300` in code; catalog values vary (`30` for AI Search output, `60` for Blob output) | Per-item time limit; a timeout is treated as a failure of that item. |
| `continue_on_error` | boolean | `true` | **Has no effect** in `ParallelExecutor` steps — per-item failure behaviour is controlled by `fail_pipeline_on_error`. Only `for_each_content` uses it. |

**Input executor settings** (`azure_blob_input_discovery`): `polling_interval_seconds` (read by the worker scheduler from the YAML; when omitted the worker uses `DEFAULT_POLLING_INTERVAL_SECONDS`, `60` in a standard deployment), `max_results` and `batch_size` (listing page size). See [Worker and vaults](10-worker-and-vaults.md).

**Condition syntax** ([`secure_condition_evaluator.py`](../contentflow-lib/contentflow/utils/secure_condition_evaluator.py)) — a safe parser, not Python `eval`. Paths address the serialised item: `id.*`, `data.*`, `summary_data.*`.

| Operators | Example (each verified) |
|---|---|
| `==`, `!=`, `>`, `>=`, `<`, `<=` | `data.classification.confidence >= 0.8` |
| `contains`, `not_contains` | `data.tags contains 'urgent'` |
| `in`, `not_in` (list literal) | `data.classification.category in ['invoice', 'receipt']` |
| `starts_with`, `ends_with`, `regex_match` | `id.filename ends_with '.pdf'` |
| `is_empty`, `is_not_empty` | `data.pdf_output.text is_not_empty` |
| `and`, `or` (no parentheses) | `id.metadata.content_type == "application/pdf" and summary_data.pages_processed > 2` |

A missing field evaluates as `None`: `==` is false, `!=` is true, `is_empty` is true, and ordering comparisons (`>`, `<`, …) raise an error. Operator words are matched as substrings, so field names containing `in`, `contains` and so on (for example `data.kind`) break the expression; `and` is split before `or`. Invalid syntax (for example parentheses) raises an error in that step. The catalog's placeholder text `metadata['type'] == "invoice"` is not valid path syntax and never matches. ContentFlow has no conditional edges: routing combines per-step `condition` settings with parallel branches — see [Conditional processing and routing](06-pipeline-authoring.md#conditional-processing-and-routing).

## Error handling and retries

| Where the error happens | `fail_pipeline_on_error: true` (catalog default) | `fail_pipeline_on_error: false` |
|---|---|---|
| One item in a `ParallelExecutor` step (exception or `timeout_secs`) | A `failed` log entry is added and the step raises: **the run fails** (other in-flight items of the step are abandoned). | A `failed` log entry is added to that item, the item continues unchanged, other items are unaffected. |
| A `BaseExecutor` step (whole batch) | The run fails. | The step's **input** is passed on unchanged. |

Out of the box, one unreadable document therefore fails a whole batch. For high-volume vault pipelines, consider `fail_pipeline_on_error: false` on extraction and AI steps and route or report failed items using `executor_logs` (`Content.get_status()` returns `failed`) — for example write them to a separate container with a `condition` on a later step.

There is no generic retry. Retries are implemented by specific executors:

| Executor | Retry settings |
|---|---|
| AI executors (`azure_openai_agent`, specialised analysers, `cross_document_comparison`) | `max_retries`, `retry_backoff_seconds`, `retry_backoff_factor`; unsupported model options are dropped and retried automatically |
| `azure_content_understanding_extractor` | `content_understanding_max_retries`, `content_understanding_retry_backoff_factor` (network errors and timeouts) |
| `ai_search_index_output` | `max_retries`, `retry_delay` per batch |

Run-level durability (API replicas re-claiming executions, worker task retries) is described in [Worker and vaults](10-worker-and-vaults.md) and [Operations](11-operations.md).

## How settings are resolved

Settings pass through three stages. Knowing them explains most surprises.

**1. Catalog validation when the pipeline is built** ([`executor_config.py`](../contentflow-lib/contentflow/executors/executor_config.py)). For every setting in the executor's catalog schema:

- A `required` setting that is missing fails the build: `Required setting '<name>' missing for executor '<type>'`.
- A missing setting gets the **catalog default**, including `null`. The catalog default therefore wins over the default in the Python code.
- Values are coerced to the declared type: `integer`/`number` are parsed, `boolean` accepts `true`/`1`/`yes` strings, and **`string` settings convert anything else with `str()`** — a YAML list or map given for a string-typed setting becomes its Python text form.
- `min`/`max` are enforced. `options` lists are only enforced for required settings (executors validate some values themselves).
- Keys that are not in the schema are passed through unchanged. A misspelled key is **silently ignored** and the default applies.

The API does not validate executor settings when a pipeline is saved (it checks the YAML structure and the secret policy), so these errors appear when an execution builds the pipeline.

**2. Reading a setting** (`BaseExecutor.get_setting`). String values are **whitespace-trimmed**; an empty string falls back to the code default. As a result, separators made only of whitespace or newlines cannot be configured (see each executor's notes) — `csv_extractor`'s `delimiter` is the one exception that accepts a tab.

**3. References.** `${ENV_VAR}` and `${keyvault:…}` are resolved when the executor is created and only when they are the **entire** value of a setting. `${inputs.*}` and `${execution.*}` are substituted earlier, by the API, anywhere inside a string:

| Syntax | Resolved by | Behaviour |
|---|---|---|
| `${ENV_VAR}` | executor (all runs) | Environment variable of the API or worker container (or your shell). If unset, the literal text is kept and a warning is logged. |
| `${keyvault:<secret-name>}` or `${keyvault:<secret-name>/<version>}` | executor (all runs) | Secret from the Key Vault at `AZURE_KEY_VAULT_URL` (or `AZURE_KEY_VAULT_ENDPOINT`), read with the workload identity and cached for 5 minutes. Failure raises — there is no fallback to the literal. |
| `${inputs.<name>}` | API execution runner | Replaced with the caller's `parameters.<name>` for `POST /api/pipelines/{id}/execute`; may appear inside a longer string. Every referenced parameter must be supplied. |
| `${execution.id}`, `${execution.pipeline_id}` | API execution runner | Replaced with the execution and pipeline ids — useful for output paths. |

`${inputs.*}` and `${execution.*}` are **only** substituted for API-triggered executions; vault pipelines run by the worker and library runs see them literally. See [API reference](09-api-reference.md).

**Value shapes.** Settings expect one of three shapes; the per-executor pages say which:

| Shape | How to write it | Settings |
|---|---|---|
| JSON in a string | YAML block scalar, for example `mappings: \|-` followed by a JSON object | `field_mapper` `mappings`, `object_mappings`, `source_id_mappings`; `field_selector` `fields`; `ai_search_index_output` `content_to_index_mappings`; `web_scraper` `selectors`; `azure_content_understanding_extractor` `content_understanding_model_mappings`; `cosmos_db_lookup` `field_mappings` |
| Comma-separated string (no spaces after commas where noted) | `file_extensions: ".pdf,.docx"` | `file_extensions`, `start_urls`, `link_patterns`, `entity_types`, `custom_entities`, `doc_intel_features` (and, with known issues, `pii_types`, `parent_data_fields`, `metadata_fields`) |
| YAML list or map (catalog type `array`/`object`) | `categories: ["a", "b"]`, nested mappings | `steps`, `categories`, `category_descriptions`, `aspects`, `custom_patterns`, `preserve_terminology`, `glossary`, `role_mapping`, `fields_to_collect`, `summary_fields_to_collect`, `comparison_fields`, `aggregations` |

## Reading the settings tables

Each executor section on the category pages contains:

- a **metadata line** — type id, catalog category, Python class and base class, link to the source file;
- a **common settings line** with the catalog defaults of `enabled`, `condition`, `fail_pipeline_on_error`, `debug_mode` and, for parallel executors, `max_concurrent`, `timeout_secs`, `continue_on_error`;
- a **settings table** generated from `executor_catalog.yaml`: **Setting** (key under `settings:`), **Type** (catalog type, which drives coercion), **Default** (catalog default, applied when the key is absent; `—` means `null`), **Required** (missing value fails the pipeline build), **Description** (catalog text plus allowed options and ranges);
- **Reads / Writes** — the exact fields consumed and produced, verified against the code;
- **Notes and gotchas** — where the code behaves differently from the catalog text, those notes take precedence.

Examples use `${BLOB_STORAGE_ACCOUNT_NAME}` and `${BLOB_STORAGE_CONTAINER_NAME}`, environment variables that a ContentFlow deployment sets on the API and worker container apps, and `/tmp/contentflow` as a writable temp folder. Placeholders such as `<search-service-name>` must be replaced.

## Executor catalog

All 37 executors in [`executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml). The catalog categories are `input`, `extract`, `analyse`, `transform`, `output`, `control_flow`, `document_set`, `pipeline` and `Utility`; the reference pages group them slightly differently (for example `fan_in_aggregator` is with control flow).

| Type (`type:`) | Display name | Catalog category | Purpose | Reference |
|---|---|---|---|---|
| `azure_blob_input_discovery` | Azure Blob Input Discovery | `input` | Lists blobs (or virtual folders) in a container and emits one Content item per blob; the only executor the worker can use for scheduled vault discovery. | [input](executors/input.md#azure-blob-input-discovery-azure_blob_input_discovery) |
| `azure_blob_content_retriever` | Azure Blob Content Retriever | `input` | Downloads each discovered blob to a temp file (and/or bytes) using the account recorded on the item. | [input](executors/input.md#azure-blob-content-retriever-azure_blob_content_retriever) |
| `content_retriever` | Content Retriever | `input` | Downloads content from a configured storage account or reads local files (library runs). | [input](executors/input.md#content-retriever-content_retriever) |
| `web_scraper` | Web Scraper | `input` | Crawls web pages with headless Chromium (Playwright) and emits one Content item per page. | [input](executors/input.md#web-scraper-web_scraper) |
| `pdf_extractor` | PDF Extractor | `extract` | Local PDF text, per-page text and image extraction with PyMuPDF (no Azure call). | [extraction](executors/extraction.md#pdf-extractor-pdf_extractor) |
| `word_extractor` | Word Extractor | `extract` | Local .docx text, paragraphs, tables, properties and images with python-docx. | [extraction](executors/extraction.md#word-extractor-word_extractor) |
| `powerpoint_extractor` | PowerPoint Extractor | `extract` | Local .pptx text, slides, tables, notes and images with python-pptx. | [extraction](executors/extraction.md#powerpoint-extractor-powerpoint_extractor) |
| `excel_extractor` | Excel Extractor | `extract` | Local .xlsx/.xlsm sheets, tables, formulas, comments and images with openpyxl. | [extraction](executors/extraction.md#excel-extractor-excel_extractor) |
| `csv_extractor` | CSV Extractor | `extract` | Parses CSV/TSV/delimited files into headers and row dictionaries. | [extraction](executors/extraction.md#csv-extractor-csv_extractor) |
| `azure_document_intelligence_extractor` | Azure Document Intelligence Extractor | `extract` | OCR, layout, markdown, tables, key-value pairs and figures with Azure AI Document Intelligence. | [extraction](executors/extraction.md#azure-document-intelligence-extractor-azure_document_intelligence_extractor) |
| `azure_content_understanding_extractor` | Azure Content Understanding Extractor | `extract` | Markdown, layout and field extraction with Azure AI Content Understanding analyzers (prebuilt or custom). | [extraction](executors/extraction.md#azure-content-understanding-extractor-azure_content_understanding_extractor) |
| `azure_openai_agent` | Azure OpenAI Analysis Agent | `analyse` | Runs a custom system prompt against a text field with an Azure OpenAI chat model; optional JSON parsing. | [ai-analysis](executors/ai-analysis.md#azure-openai-analysis-agent-azure_openai_agent) |
| `azure_openai_embeddings` | Azure OpenAI Embeddings | `analyse` | Generates an embedding vector for one text field per item. | [ai-analysis](executors/ai-analysis.md#azure-openai-embeddings-azure_openai_embeddings) |
| `text_summarizer` | Text Summarizer | `analyse` | Summarises a text field with configurable length, style and focus. | [ai-analysis](executors/ai-analysis.md#text-summarizer-text_summarizer) |
| `entity_extractor` | Entity Extraction | `analyse` | Named-entity extraction (people, organisations, dates, custom types) as JSON. | [ai-analysis](executors/ai-analysis.md#entity-extraction-entity_extractor) |
| `sentiment_analyser` | Sentiment Analyser | `analyse` | Document, sentence or aspect-level sentiment with confidence and emotions. | [ai-analysis](executors/ai-analysis.md#sentiment-analyser-sentiment_analyser) |
| `content_classifier` | Content Classifier | `analyse` | Single- or multi-label classification into your categories. | [ai-analysis](executors/ai-analysis.md#content-classifier-content_classifier) |
| `pii_detector` | PII Detector | `analyse` | Detects PII and optionally returns redacted, masked or labelled text (LLM-based). | [ai-analysis](executors/ai-analysis.md#pii-detector-pii_detector) |
| `keyword_extractor` | Keyword Extractor | `analyse` | Keywords, key phrases and optional topics with relevance scores. | [ai-analysis](executors/ai-analysis.md#keyword-extractor-keyword_extractor) |
| `language_detector` | Language Detector | `analyse` | Detects the language(s), script and dialect of a text field. | [ai-analysis](executors/ai-analysis.md#language-detector-language_detector) |
| `content_translator` | Content Translator | `analyse` | Translates a text field with style, glossary and do-not-translate terms. | [ai-analysis](executors/ai-analysis.md#content-translator-content_translator) |
| `recursive_text_chunker` | Recursive Text Chunker | `transform` | Splits extracted text into overlapping chunks with page tracking for RAG. | [transformation](executors/transformation.md#recursive-text-chunker-recursive_text_chunker) |
| `table_row_splitter` | Table Row Splitter | `transform` | Fans a table (or any list of dicts, such as chunks) out into one Content item per row. | [transformation](executors/transformation.md#table-row-splitter-table_row_splitter) |
| `field_mapper` | Field Mapper | `transform` | Renames, moves, combines and templates fields; copies identifier fields into data. | [transformation](executors/transformation.md#field-mapper-field_mapper) |
| `field_selector` | Field Selector | `transform` | Keeps or removes fields by name or wildcard to shape payloads and drop sensitive data. | [transformation](executors/transformation.md#field-selector-field_selector) |
| `gptrag_search_index_document_generator` | GPT-RAG Search Index Document Generator | `transform` | Builds Azure AI Search documents that follow the GPT-RAG index schema. | [transformation](executors/transformation.md#gpt-rag-search-index-document-generator-gptrag_search_index_document_generator) |
| `cosmos_db_lookup` | Cosmos DB Lookup | `transform` | Enriches items with point reads or parameterised queries against Azure Cosmos DB for NoSQL. | [transformation](executors/transformation.md#cosmos-db-lookup-cosmos_db_lookup) |
| `azure_blob_output` | Azure Blob Output | `output` | Writes each item (or one field) as JSON to Azure Blob Storage with path templates. | [output](executors/output.md#azure-blob-output-azure_blob_output) |
| `ai_search_index_output` | AI Search Index Output | `output` | Pushes documents or per-chunk documents into an Azure AI Search index. | [output](executors/output.md#ai-search-index-output-ai_search_index_output) |
| `pass_through` | Pass Through | `Utility` | Returns its input unchanged; a placeholder, join point or debugging aid. | [control-flow-and-pipelines](executors/control-flow-and-pipelines.md#pass-through-pass_through) |
| `fan_in_aggregator` | Fan-In Aggregator | `transform` | Joins parallel branches and merges items by canonical_id. | [control-flow-and-pipelines](executors/control-flow-and-pipelines.md#fan-in-aggregator-fan_in_aggregator) |
| `for_each_content` | For Each Content | `control_flow` | Runs an inline chain of executors over each item with bounded concurrency. | [control-flow-and-pipelines](executors/control-flow-and-pipelines.md#for-each-content-for_each_content) |
| `subpipeline` | Sub-pipeline | `pipeline` | Embeds another named pipeline from the same YAML file (library runs only). | [control-flow-and-pipelines](executors/control-flow-and-pipelines.md#sub-pipeline-subpipeline) |
| `document_set_initializer` | Document Set Initializer | `document_set` | Tags items with document-set id, role, order and total. | [document-sets](executors/document-sets.md#document-set-initializer-document_set_initializer) |
| `document_set_collector` | Document Set Collector | `document_set` | Consolidates the items of each document set into one Content item. | [document-sets](executors/document-sets.md#document-set-collector-document_set_collector) |
| `cross_document_comparison` | Cross-Document Comparison | `document_set` | LLM comparison, trends and variances across the documents of a set. | [document-sets](executors/document-sets.md#cross-document-comparison-cross_document_comparison) |
| `cross_document_field_aggregator` | Cross-Document Field Aggregator | `document_set` | Deterministic sum/avg/min/max/delta/% change/trend across a set. | [document-sets](executors/document-sets.md#cross-document-field-aggregator-cross_document_field_aggregator) |

## Choosing executors

### Extracting documents

| | `pdf_extractor` | `azure_document_intelligence_extractor` | `azure_content_understanding_extractor` |
|---|---|---|---|
| Formats | PDF with a text layer | PDF, images, Office and HTML ([supported formats](https://learn.microsoft.com/azure/ai-services/document-intelligence/prebuilt/layout)) | Documents, images, audio and video, depending on the analyzer |
| Scanned / image-only pages | No OCR — empty text | OCR | OCR |
| Output | Plain text and per-page text | Markdown or text, tables (cells), key-value pairs, figures, page lines | Raw analyzer JSON: markdown, fields, tables, figures (map with `field_mapper`) |
| Structured fields | — | Prebuilt and custom Document Intelligence models | Prebuilt analyzers (invoice, receipt, ID, tax, contract…) and custom analyzers with generative field extraction |
| Service cost | None (worker compute) | Per page | Per page or minute plus generative model tokens |
| Latency | Milliseconds per page | Seconds | Seconds to minutes (asynchronous polling) |
| Configuration | None | `doc_intelligence_endpoint` required (no default) | Endpoint defaults to `AZURE_CONTENT_UNDERSTANDING_ENDPOINT` |
| Page numbers in `recursive_text_chunker` | Yes | Approximate | No |

Rules of thumb for architects:

- Start with **`pdf_extractor`** for born-digital PDFs in high volume; it is free, fast and has no network dependency.
- Use **Document Intelligence `prebuilt-layout` with markdown** when documents are scanned or tables and headings must survive into RAG chunks, or when the customer already has Document Intelligence custom models.
- Use **Content Understanding** for field extraction across varied layouts (invoices from many suppliers, ID documents), for multimodal content, and when the customer is standardising on Microsoft Foundry. It needs completion and embedding model deployments, which a ContentFlow deployment provides.
- For Office files, the local **`word_extractor`**, **`powerpoint_extractor`** and **`excel_extractor`** are cheaper and keep native structure (paragraph styles, slides, notes, cells); Document Intelligence and Content Understanding produce more consistent markdown across formats.
- **CSV/TSV**: `csv_extractor`; then `table_row_splitter` for row-level processing.

### Retrieving content

`azure_blob_input_discovery` + `azure_blob_content_retriever` for vault (scheduled) and batch pipelines; `content_retriever` with `blob_storage_account` for API-triggered runs that pass blob references in the request. Details: [Input executors](executors/input.md#choosing-an-input-pattern).

### AI analysis

- Use a **specialised executor** (`text_summarizer`, `entity_extractor`, `sentiment_analyser`, `content_classifier`, `keyword_extractor`, `language_detector`, `content_translator`, `pii_detector`) for standard tasks: prompts and JSON shapes are built for you from settings.
- Use **`azure_openai_agent`** for anything bespoke — your own instructions and JSON schema (`parse_response_as_json: true`).
- Long documents: chunk first, then analyse per chunk (see [AI analysis](executors/ai-analysis.md#chaining-several-analyses)).
- PII redaction with `pii_detector` is LLM-based; for compliance-grade redaction consider a dedicated service in a [custom executor](08-custom-executors.md).

### Building RAG indexes

| Pattern | Steps | Use when |
|---|---|---|
| GPT-RAG documents | extract → `recursive_text_chunker` → `gptrag_search_index_document_generator` → `ai_search_index_output` (`index_mode: chunks`, `chunk_iterator_field: search_documents`) | The index follows the GPT-RAG schema and vectorises with integrated vectorization. |
| Self-managed vectors | extract → `recursive_text_chunker` → `table_row_splitter` (`table_field: chunks`) → `azure_openai_embeddings` → `ai_search_index_output` (`index_mode: document`, key `id.unique_id`) | You control embeddings and index schema. |
| Content Understanding | `azure_content_understanding_extractor` (`prebuilt-documentSearch`) → `field_mapper` (markdown) → chunk → one of the above | Mixed or scanned content, figures and descriptions matter. |

End-to-end variants with business context are in [Solution scenarios](15-solution-scenarios.md).

### Control flow

`condition` to skip steps per item; parallel and join edges with `fan_in_aggregator` for concurrent independent steps; `for_each_content` for per-item chains (works in hosted runs); `subpipeline` only for library runs. See [Control flow and pipelines](executors/control-flow-and-pipelines.md#choosing-a-control-flow-pattern).

## Authentication and credentials

**Managed identity first.** Every Azure-facing executor supports `default_azure_credential`, which in the library is a chain of Azure CLI → environment credential → managed identity (using `AZURE_CLIENT_ID`, the user-assigned identity of the API and worker container apps). In Azure the user-assigned identity is used; on a developer machine the `az login` identity is used, so developers need the same data-plane roles on test resources. `cosmos_db_lookup` uses the Azure Identity `DefaultAzureCredential`, which also honours `AZURE_CLIENT_ID`.

**Credential settings by executor**

| Executor | Credential type setting | Supported values | Secret setting (must be a reference) |
|---|---|---|---|
| `azure_blob_input_discovery` | `blob_storage_credential_type` | `default_azure_credential`, `azure_key_credential` | `blob_storage_account_key` |
| `azure_blob_content_retriever` | — | managed identity only | — |
| `content_retriever` | `blob_storage_account_credential_type` | `default_azure_credential`, `azure_key_credential` | `blob_storage_account_key` |
| `azure_document_intelligence_extractor` | `doc_intelligence_credential_type` | `default_azure_credential` (key mode is broken — see notes) | `doc_intelligence_credential_key` |
| `azure_content_understanding_extractor` | `content_understanding_credential_type` | `default_azure_credential`, `azure_key_credential` (the catalog's `subscription_key` option is rejected) | `content_understanding_subscription_key` |
| AI executors, `azure_openai_embeddings`, `cross_document_comparison` | `credential_type` | `default_azure_credential`, `azure_key_credential` | `api_key` |
| `ai_search_index_output` | `ai_search_credential_type` | `default_azure_credential`, `azure_key_credential` | `ai_search_api_key` |
| `azure_blob_output` | `credential_type` | `default_azure_credential`, `azure_key_credential` | `credential_key` |
| `cosmos_db_lookup` | `credential_type` | `key` (catalog default), `default_azure_credential` | `cosmos_key` |

**Secret policy.** The API rejects a pipeline on create or update if any setting whose name denotes a credential holds a literal value. Names are matched when they equal, or end with `_` followed by, one of: `api_key`/`apikey`, `account_key`, `access_key`, `subscription_key`, `credential_key`, `cosmos_key`, `primary_key`, `secondary_key`, `private_key`, `client_secret`, `secret`, `password`, `passwd`, `sas_token`, `sas`, `token`, `connection_string`. The value must be a whole `${keyvault:<secret-name>}` (recommended) or `${ENV_VAR}` reference; otherwise the API returns *"Credential settings must reference a secret instead of holding a literal value…"* with the offending paths. Literal values in older definitions are masked when pipelines are read. The ContentFlow deployment creates a Key Vault, sets `AZURE_KEY_VAULT_URL` on the API and worker, and grants the workload identity **Key Vault Secrets User**. Details: [Security](04-security.md).

```yaml
    - id: index
      type: ai_search_index_output
      settings:
        ai_search_account: <search-service-name>
        ai_search_index: <index-name>
        ai_search_credential_type: azure_key_credential
        ai_search_api_key: "${keyvault:search-admin-key}"
        content_to_index_mappings: '{"id.unique_id": "id", "summary": "summary"}'
```

**Deployment-provided defaults.** A ContentFlow deployment sets these environment variables on the API and worker container apps; executors use them as defaults or you can reference them with `${…}`:

| Variable | Used by |
|---|---|
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT_NAME` | Default endpoint and chat deployment of the AI executors (fallback deployment `gpt-6.1-sol`). Optional `AZURE_OPENAI_RETIRED_DEPLOYMENTS` controls which deployment names are treated as retired. |
| `AZURE_CONTENT_UNDERSTANDING_ENDPOINT` and `AZURE_CONTENT_UNDERSTANDING_COMPLETION_MODEL`, `…_COMPLETION_DEPLOYMENT`, `…_EMBEDDING_MODEL`, `…_EMBEDDING_DEPLOYMENT` | Content Understanding endpoint and model mappings; the embedding deployment can be reused by `azure_openai_embeddings`. |
| `AZURE_KEY_VAULT_URL` | `${keyvault:…}` references. |
| `AZURE_CLIENT_ID` | Selects the user-assigned managed identity. |
| `BLOB_STORAGE_ACCOUNT_NAME`, `BLOB_STORAGE_CONTAINER_NAME` | The deployment's storage account and documents container — convenient `${…}` references in pipelines. |

See [Configuration reference](12-configuration-reference.md) for the full list.

**RBAC for the workload identity**

| Resource | Role | Needed by | Granted by a ContentFlow deployment |
|---|---|---|---|
| ContentFlow storage account | Storage Blob Data Contributor | Discovery, retrievers, Blob output | Yes |
| Customer storage account | Storage Blob Data Reader (read) / Contributor (write) | Discovery, retrievers / Blob output | No |
| ContentFlow Foundry (AI Services) account | Azure AI User | AI executors, embeddings, Content Understanding, Document Intelligence on the same account | Yes |
| Other Azure OpenAI resource | Cognitive Services OpenAI User | AI executors, embeddings | No |
| Other Document Intelligence / AI Services resource | Cognitive Services User | Document Intelligence, Content Understanding | No |
| Azure AI Search | Search Index Data Contributor (role-based access enabled on the service) | `ai_search_index_output` | No — AI Search is not provisioned |
| Azure Cosmos DB with reference data | Cosmos DB Built-in Data Reader (data-plane role) | `cosmos_db_lookup` | No |
| ContentFlow Key Vault | Key Vault Secrets User | `${keyvault:…}` references | Yes |

**Networking.** Storage and AI Search endpoints are built from account names with Azure public cloud DNS suffixes (`blob.core.windows.net`, `search.windows.net`); AI endpoints are configurable. In `private` deployment mode, ContentFlow's own resources are reached through private endpoints. Customer-owned resources used by executors (another storage account, AI Search, Cosmos DB, Document Intelligence) need private endpoints and DNS resolution from the workload VNet, and `web_scraper` needs outbound internet access through your egress path. See [Deployment guide](03-deployment-guide.md) and [Security](04-security.md).

## Executors outside the catalog

Only catalog executors can be used in pipelines; the following code exists in the repository but is **not registered** and should be treated as reference material:

| Code | Status |
|---|---|
| Knowledge graph executors (`knowledge_graph_entity_extractor`, `knowledge_graph_writer`, `knowledge_graph_query`, `knowledge_graph_enrichment`) with the Cosmos DB for Apache Gremlin connector | Preview code, commented out of the package exports and absent from the catalog. The entity extractor and enrichment modules import a connector module that does not exist (`ai_inference_connector`). The design is described in `contentflow-lib/samples/17-knowledge-graph`. |
| Legacy batch modules (`batch_processor.py`, `batch_aggregator.py`, `batch_splitter.py`, `parallel.py`, `subworkflow.py`) | Do not import (they depend on a removed `DocumentExecutor` base class and an older library). Superseded by `ParallelExecutor`, `table_row_splitter`, `fan_in_aggregator`, `for_each_content` and `subpipeline`. Some older samples (02, 28, 32) still reference them. |
| Experimental executors ([`executors/experimental`](../contentflow-lib/contentflow/executors/experimental)) | **Experimental.** Multi-agent design (`TaskDecomposerExecutor`, `AgentRoleDesignerExecutor`, `AgentPromptGeneratorExecutor`, `CommunicationProtocolDesignerExecutor`, `MultiAgentOrchestratorExecutor`, `MultiAgentSimulatorExecutor`, `AgentSystemOptimizerExecutor`), financial analysis (`FinancialRatioCalculatorExecutor`, `CreditRiskScorerExecutor`, `FraudDetectionAnalyzerExecutor`, `FinancialReportGeneratorExecutor`), contract analysis (`ContractClauseExtractorExecutor`, `ContractRiskAnalyzerExecutor`, `ContractComparisonEngineExecutor`, `ObligationTrackerExecutor`) and `DataValidatorExecutor`. Not in the catalog, so type names such as `task_decomposer` in the folder's README do not resolve; the package currently fails to import with the pinned Agent Framework version (it imports `AzureOpenAIResponsesClient` from `agent_framework.azure`). |

To turn any of these into a supported executor, fix it, register it in the catalog and test it as described in [Custom executors](08-custom-executors.md).

## Known issues and limitations

Verified against the current code; each item links to the executor notes with workarounds.

| Area | Issue |
|---|---|
| All | `enabled: false` on a middle step disconnects every later step ([Common settings](#common-settings)). `continue_on_error` has no effect in `ParallelExecutor` steps. String settings are whitespace-trimmed. |
| [`recursive_text_chunker`](executors/transformation.md#recursive-text-chunker-recursive_text_chunker) | `separators` is a sequence of single characters, not a comma list; the default effectively splits on commas first. Use `".\n ,"`. |
| [`pii_detector`](executors/ai-analysis.md#pii-detector-pii_detector) | `pii_types` is iterated character by character. |
| [`language_detector`](executors/ai-analysis.md#language-detector-language_detector) | Result stored as a JSON string; add `parse_response_as_json: true`. |
| [`azure_document_intelligence_extractor`](executors/extraction.md#azure-document-intelligence-extractor-azure_document_intelligence_extractor) | Key authentication fails; use managed identity. |
| [`azure_content_understanding_extractor`](executors/extraction.md#azure-content-understanding-extractor-azure_content_understanding_extractor) | Catalog option `subscription_key` is rejected (use `azure_key_credential`); 60 s default analysis timeout; updates resource-level model defaults. |
| [`cosmos_db_lookup`](executors/transformation.md#cosmos-db-lookup-cosmos_db_lookup) | `field_mappings` is never parsed, so every lookup fails. |
| [`table_row_splitter`](executors/transformation.md#table-row-splitter-table_row_splitter) | `parent_data_fields` iterated character by character; tab `csv_delimiter` falls back to comma; items without the table are dropped. |
| [`azure_blob_output`](executors/output.md#azure-blob-output-azure_blob_output) | `metadata_fields` iterated character by character; `${execution.id}` renders as `$unknown` outside API runs. |
| [`subpipeline`](executors/control-flow-and-pipelines.md#sub-pipeline-subpipeline) | Fails in API and worker runs; the next step runs once per nested step. |
| [`for_each_content`](executors/control-flow-and-pipelines.md#for-each-content-for_each_content) | Inner steps ignore `enabled` and `condition`. |
| [`web_scraper`](executors/input.md#web-scraper-web_scraper) | Chromium is not installed in the stock images; `render_js` unused; patterns without `*` ignored. |
| [Retrievers](executors/input.md#choosing-an-input-pattern) | Default `temp_folder` is relative to a root-owned directory in the non-root containers; temp files are not cleaned up. |
| [`azure_blob_input_discovery`](executors/input.md#azure-blob-input-discovery-azure_blob_input_discovery) | Spaces in `file_extensions` break matching; sorting is per listing page. |
| [`azure_openai_embeddings`](executors/ai-analysis.md#azure-openai-embeddings-azure_openai_embeddings) | Token fetched once per executor instance; no retries. |
| [`content_translator`](executors/ai-analysis.md#content-translator-content_translator) | `include_source` has no effect. |
