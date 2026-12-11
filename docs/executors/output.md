# Output executors

Output executors persist results outside the pipeline: JSON documents in Azure Blob Storage, or documents and chunks in an Azure AI Search index. Both are `ParallelExecutor`s that write one item at a time with bounded concurrency and record what they wrote in `summary_data`.

Back to the [executor reference](../07-executor-reference.md) · Related: [Transformation executors](transformation.md) · [Security](../04-security.md)

**Contents**

- [Azure Blob Output (`azure_blob_output`)](#azure-blob-output-azure_blob_output)
- [AI Search Index Output (`ai_search_index_output`)](#ai-search-index-output-ai_search_index_output)
- [Output design checklist](#output-design-checklist)

## Azure Blob Output (`azure_blob_output`)

**Type:** `azure_blob_output` · **Catalog category:** `output` · **Class:** `AzureBlobOutputExecutor` (ParallelExecutor) · **Source:** [azure_blob_output_executor.py](../../contentflow-lib/contentflow/executors/azure_blob_output_executor.py)

Serialises each item — the whole `Content` object or one field of `data` — to JSON (optionally gzip or zip compressed) and uploads it to `<container_name>/<path_template><filename_template>`.

**When to use:** archiving extraction and analysis results, handing results to downstream systems (Microsoft Fabric, Synapse, Logic Apps, Event Grid subscribers on the container), and debugging pipelines.

**Reads:** the whole item (`id`, `summary_data`, `data`, `executor_logs`) or `data[content_field]` (dot path; a missing field writes `{}`).

**Writes:** the blob, plus `summary_data.blob_output` = `blob_path`, `blob_size`, `blob_url`, `blob_etag`, `blob_version_id`, `blob_last_modified`, `write_status`. On failure `summary_data.write_status: error` and `write_error`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`60`, 1–300), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `storage_account_name` | string | — | **yes** | Azure Storage account name |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `credential_key` | string | — | no | Storage account key (required for azure_key_credential) |
| `container_name` | string | — | **yes** | Target blob container name |
| `path_template` | string | `"{executor_id}/{year}/{month}/{day}/"` | no | Path pattern for organizing blobs (supports content {field}, date variables: {year}, {month}, {day} and special variables {executor_id}, {timestamp}) |
| `filename_template` | string | `"{id.unique_id}_{timestamp}.json"` | no | Filename pattern (supports content {field} placeholders, date variables: {year}, {month}, {day} and special variables {timestamp}) |
| `content_field` | string | — | no | Field containing content data to write (null = write entire Content item). Must be a field in the 'content.data' dictionary. |
| `metadata_fields` | array | — | no | Content fields to store as blob metadata, as a list or comma-separated text of field paths (null = no metadata) |
| `compression` | string | — | no | Compression type for blob content. Options: `gzip`, `zip`. |
| `overwrite_existing` | boolean | `true` | no | Whether to overwrite existing blobs |
| `add_timestamp` | boolean | `true` | no | Add written_at timestamp to blob metadata |
| `pretty_print` | boolean | `true` | no | Pretty print JSON output with indentation |

**Path and filename templates.** `path_template` and `filename_template` are concatenated as-is, so `path_template` must end with `/`. Placeholders are `{…}` with these values:

| Placeholder | Value |
|---|---|
| `{id.unique_id}`, `{id.canonical_id}`, `{id.filename}` | From the item identifier (only these three `id` fields are available) |
| `{document_id}` | `id.canonical_id`, or `id.unique_id` when empty |
| `{<field>}`, `{<field>.<nested>}` | Any `data` or `summary_data` value (for example `{classification.category}`) |
| `{timestamp}` | UTC `YYYYMMDD_HHMMSS` |
| `{year}`, `{month}`, `{day}`, `{date}` | UTC date parts; `{date}` is `YYYY-MM-DD` |
| `{executor_id}` | The executor's `id` |
| `{created_year}`, `{created_month}`, `{created_day}` | From `data.created_at` (ISO 8601), when present |

Values have `/` and `\` replaced by `_` (so `{document_id}`, a URL, becomes one long segment — prefer `{id.unique_id}` or `{id.filename}`). Unknown placeholders become `unknown`.

**Execution-scoped paths with `${execution.id}`.** `${execution.id}` and `${execution.pipeline_id}` are replaced anywhere in the definition before the run, which lets you write every execution's output to its own folder: by the API with the execution id, by the vault worker with the vault execution id, and in library runs with a new UUID per `execute()` call (or the `execution_id` you pass to `PipelineExecutor`) and the pipeline name.

**Azure prerequisites:** **Storage Blob Data Contributor** on the target container or account (granted by a ContentFlow deployment on its own storage account). The container must already exist. With `credential_type: azure_key_credential`, `credential_key` must be a secret reference. In private mode the account must be reachable through a private endpoint.

**Example — API-triggered run, one folder per execution**

```yaml
pipeline:
  name: classify-and-archive
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
    - id: classify
      type: content_classifier
      settings:
        input_field: pdf_output.text
        categories: ["invoice", "contract", "other"]
    - id: archive
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: results
        path_template: "executions/${execution.id}/{classification.category}/"
        filename_template: "{id.unique_id}.json"
        compression: gzip
        overwrite_existing: true
  execution_sequence: [retrieve, extract, classify, archive]
```

A run with execution id `exec_3f9a…` writes, for example, `results/executions/exec_3f9a…/invoice/63e211ab….json.gz`.

**Example — vault pipeline, write only the extracted fields**

```yaml
pipeline:
  name: invoice-fields-to-lake
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: invoices
        file_extensions: ".pdf"
    - id: retrieve
      type: azure_blob_content_retriever
      settings:
        temp_folder: /tmp/contentflow
    - id: invoice
      type: azure_content_understanding_extractor
      settings:
        analyzer_id: prebuilt-invoice
    - id: fields
      type: field_mapper
      settings:
        mappings: |-
          { "content_understanding_result.result.contents.fields": "invoice_fields" }
        list_handling: first
    - id: write
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: curated
        path_template: "invoices/{year}/{month}/{day}/"
        filename_template: "{id.filename}.json"
        content_field: invoice_fields
        pretty_print: false
  execution_sequence: [discover, retrieve, invoice, fields, write]
```

**Notes and gotchas**

- `metadata_fields` takes a YAML list or comma-separated text of field paths (`title, id.filename, summary_data.pages_processed`); dots become `_` in metadata names and values are written as strings. `written_at` is added when `add_timestamp` is `true`.
- When writing whole items, raw bytes in `data` (for example `data.content` from a retriever) are decoded as UTF-8 with replacement characters, and base64 images inflate the JSON. Remove them first with [`field_selector`](transformation.md#field-selector-field_selector) or write a single `content_field`.
- With `overwrite_existing: false`, an existing blob makes that item fail.
- `compression: zip` stores a single entry named `content.json`.
- Blob output is not the API's execution result store: the API keeps its own execution records and results (see [API reference](../09-api-reference.md)).

## AI Search Index Output (`ai_search_index_output`)

**Type:** `ai_search_index_output` · **Catalog category:** `output` · **Class:** `AISearchIndexOutputExecutor` (ParallelExecutor) · **Source:** [ai_search_index_output.py](../../contentflow-lib/contentflow/executors/ai_search_index_output.py)

Maps fields from each item (or from each element of a chunk list) to index fields and pushes them to an Azure AI Search index with the REST API, in batches, with retries.

**When to use:** the final step of RAG ingestion pipelines — typically after [`gptrag_search_index_document_generator`](transformation.md#gpt-rag-search-index-document-generator-gptrag_search_index_document_generator) (chunk mode) or after the chunk fan-out with embeddings (document mode).

**Modes**

| `index_mode` | One search document per… | Mapping sources |
|---|---|---|
| `chunks` | element of the list at top-level `data[chunk_iterator_field]` | item-level values (`id.unique_id`, `id.canonical_id`, `id.filename`, `data.*`, `summary_data.*` merged at the top level) and then the chunk's own keys, which win; a `chunk.` prefix in a source path is ignored |
| `document` | item | item-level values as above; `indexed_at` (UTC ISO timestamp) is added when `add_timestamp` |

**Reads:** values named in `content_to_index_mappings` (`{"<source path>": "<index field>"}`). Values that are not JSON-native are converted with the same safe-JSON rules as blob output. **Writes:** the index; `summary_data.indexed_count`, `index_status` (`success`/`error`) and `index_error`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`30.0`, 1–300), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `ai_search_account` | string | — | **yes** | Azure AI Search account name |
| `ai_search_credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `ai_search_api_key` | string | — | no | Azure AI Search API key (if using azure_key_credential) |
| `ai_search_api_version` | string | `"2025-11-01-preview"` | no | Azure AI Search API version |
| `ai_search_index` | string | — | **yes** | Name of the Azure AI Search index to write to |
| `index_mode` | string | `"chunks"` | no | Index entire document or chunks separately. Options: `document`, `chunks`. |
| `chunk_iterator_field` | string | `"chunks"` | no | Field containing list of chunks when indexing in 'chunks' mode |
| `content_to_index_mappings` | object | — | no | Source field path -> index field name mappings, as a YAML mapping or JSON text (required). In chunks mode, chunk fields win over item fields. |
| `index_action_type` | string | `"mergeOrUpload"` | no | Azure AI Search index action for every document: upload (replace), merge (update existing documents only), mergeOrUpload, or delete (only the key field is used). Options: `upload`, `merge`, `mergeOrUpload`, `delete`. |
| `batch_size` | integer | `100` | no | Number of documents to index per batch. Range: 1–1000. |
| `add_timestamp` | boolean | `true` | no | Add indexed_at timestamp to documents |
| `max_retries` | integer | `3` | no | Maximum retry attempts for failed indexing. Range: 0–10. |
| `retry_delay` | number | `1.0` | no | Delay between retries in seconds. Range: 0.1–60.0. |

**Azure prerequisites:** an Azure AI Search service and an index whose fields (including the key field and any vector fields) match your mappings — ContentFlow does not create indexes or provision AI Search. With `ai_search_credential_type: default_azure_credential` (recommended), enable role-based access on the search service ("API access control" set to RBAC or both) and assign the workload identity **Search Index Data Contributor** on the index or service. With `azure_key_credential`, `ai_search_api_key` must be a secret reference to an admin key. In private mode, add a private endpoint for the search service that the workload VNet can resolve (`<service>.search.windows.net` is the endpoint used).

**Example — per-chunk documents with vectors (document mode)**

```yaml
pipeline:
  name: rag-vectors
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
    - id: chunk
      type: recursive_text_chunker
      settings:
        input_field: pdf_output.text
        separators: ["\n\n", "\n", ". ", " "]
    - id: chunk_items
      type: table_row_splitter
      settings:
        table_field: chunks
        table_format: list_of_dicts
        row_id_prefix: chunk
    - id: embed
      type: azure_openai_embeddings
      settings:
        endpoint: "${AZURE_OPENAI_ENDPOINT}"
        deployment_name: "${AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT}"
        input_field: row_data.text
        output_field: content_vector
    - id: index
      type: ai_search_index_output
      settings:
        ai_search_account: <search-service-name>
        ai_search_index: <index-name>
        index_mode: document
        content_to_index_mappings: |-
          {
            "id.unique_id": "id",
            "parent_id": "parent_id",
            "row_data.text": "content",
            "row_data.page_number": "page",
            "content_vector": "contentVector",
            "id.filename": "filename"
          }
        batch_size: 100
        max_retries: 3
        retry_delay: 2.0
  execution_sequence: [retrieve, extract, chunk, chunk_items, embed, index]
```

`id.unique_id` of a chunk item is a SHA-1 hash — a valid, stable search key, so re-running the pipeline updates documents instead of duplicating them. For the chunk-mode pattern with GPT-RAG documents, see the [GPT-RAG generator example](transformation.md#gpt-rag-search-index-document-generator-gptrag_search_index_document_generator).

**Notes and gotchas**

- `content_to_index_mappings` is required and takes a YAML mapping or JSON text; without it executor creation fails with a clear error.
- Only `id.unique_id`, `id.canonical_id` and `id.filename` are available from the identifier. Map other identifier fields into `data` first with [`field_mapper`](transformation.md#field-mapper-field_mapper) `source_id_mappings`.
- AI Search keys allow only letters, digits, `_`, `-` and `=`. Do not map `id.canonical_id` (a URL) to the key field.
- `index_action_type` is sent as the action of every document: `upload` (replace), `merge` (update fields of existing documents; missing documents fail), `mergeOrUpload` (default) or `delete` (only the key field is used). A pipeline with `index_action_type: delete` over the same mappings removes the documents of the given items; propagating deletions of source files still needs a process that feeds those items.
- `chunk_iterator_field` is a top-level key (no dot paths). In chunk mode `add_timestamp` is not applied.
- `timeout_secs` (catalog default 30 s) bounds indexing of one item including all its batches and retries; raise it for items with many chunks.
- A partial success response (HTTP 207) is treated as a failure for the whole batch and retried.

## Output design checklist

- **Idempotency.** Use stable names and keys (`{id.unique_id}`, chunk `id.unique_id`) so that re-runs overwrite rather than duplicate. Re-runs happen: operators re-execute pipelines, vault crawls re-emit modified blobs, and the API's durable runner re-claims an execution whose replica died (up to `EXECUTION_MAX_ATTEMPTS`, default 3).
- **Size.** Drop raw service results, bytes and images with `field_selector` before writing; Content Understanding and Document Intelligence full results can be several MB per document.
- **Sensitive data.** Outputs contain extracted text. Choose containers and indexes with the right access controls, and redact with `pii_detector` or remove fields before output where required (see [Security](../04-security.md)).
- **Separation.** Write results to a different container than the source documents so that discovery on the source container does not pick them up.
