# Input executors

Input executors bring content into a pipeline: they discover blobs, download them to the worker's local disk, or crawl web pages. This page covers every executor in the catalog's `input` category, with exact settings, the fields each one writes, RBAC prerequisites and copy-paste YAML.

Back to the [executor reference](../07-executor-reference.md) · Related: [Pipeline authoring](../06-pipeline-authoring.md) · [Worker and vaults](../10-worker-and-vaults.md)

**Contents**

- [Choosing an input pattern](#choosing-an-input-pattern)
- [Azure Blob Input Discovery (`azure_blob_input_discovery`)](#azure-blob-input-discovery-azure_blob_input_discovery)
- [Azure Blob Content Retriever (`azure_blob_content_retriever`)](#azure-blob-content-retriever-azure_blob_content_retriever)
- [Content Retriever (`content_retriever`)](#content-retriever-content_retriever)
- [Web Scraper (`web_scraper`)](#web-scraper-web_scraper)

## Choosing an input pattern

| Scenario | First steps | Why |
|---|---|---|
| Vault pipeline that the worker runs on a schedule | `azure_blob_input_discovery` → `azure_blob_content_retriever` | Discovery is the only catalog executor that implements the `InputExecutor` crawl contract the worker calls; it records the storage account on each item, which the blob retriever then uses. |
| On-demand run through `POST /api/pipelines/{id}/execute` with blob references | `content_retriever` (with `blob_storage_account`) | The API normalises caller-supplied items to `source_type: azure_blob` and sets `id.source_name` to `request` unless the caller supplies it, so a retriever that takes the account from its own settings is the robust choice. |
| Batch run over a prefix, triggered through the API | `azure_blob_input_discovery` → `azure_blob_content_retriever` | Discovery ignores its input and lists the container, so the request can carry no content. Use `${inputs.<name>}` for the prefix. |
| Local development with files on disk | `content_retriever` with `source_type: local_file` items | Reads local paths; the hosted API only accepts `azure_blob` items by default. |
| Public web content | `web_scraper` | Headless Chromium crawl; produces one item per page. |

> [!IMPORTANT]
> Downloaded files are written to `temp_folder` — by default `<system temp dir>/contentflow` (`/tmp/contentflow` in the containers, writable by the non-root user) — with a unique name per item, and are **deleted when the pipeline run ends** (set `cleanup_temp_files: false` to keep them, for example while debugging locally). `data.temp_file_path` is therefore only meaningful during the run. Container local storage is ephemeral; plan for the size of the largest batch.

## Azure Blob Input Discovery (`azure_blob_input_discovery`)

**Type:** `azure_blob_input_discovery` · **Catalog category:** `input` · **Class:** `AzureBlobInputDiscoveryExecutor` (InputExecutor) · **Source:** [azure_blob_input_discovery.py](../../contentflow-lib/contentflow/executors/azure_blob_input_discovery.py)

Lists the blobs in one container (optionally under a prefix) and returns one new `Content` item per blob, or one item per immediate sub-folder in `virtual_folders` mode. It does not download anything; follow it with [`azure_blob_content_retriever`](#azure-blob-content-retriever-azure_blob_content_retriever).

**When to use:** every vault pipeline (the worker requires it), batch processing of a folder, and document-set pipelines that treat each sub-folder as a set.

**Reads:** nothing from the incoming items, except the value at `prefix_from_input_field` when the input is a single `Content` item.

**Writes:** a new list of items. For each blob:

| Field | Value |
|---|---|
| `id.canonical_id` | `https://<account>.blob.core.windows.net/<container>/<blob-path>` |
| `id.unique_id` | SHA-1 of `<account>/<container>/<blob-path>` (stable across runs) |
| `id.source_name` / `id.source_type` | `<account>` / `azure_blob` |
| `id.container`, `id.path`, `id.filename` | container, full blob path, last path segment |
| `id.metadata` | `size`, `last_modified`, `content_type`, plus `blob_metadata` when `include_metadata` is `true` and the blob has metadata |
| `data` | `{}` (empty) |
| `executor_logs[]` | one `completed` entry with `blob_discovered` and `container` |

In `virtual_folders` mode each item has `id.canonical_id` `folder://<container>/<prefix><folder>/`, `id.source_type` `azure_blob_folder`, and `data` = `folder_prefix`, `folder_name`, `file_count`, `container_name`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `blob_storage_account` | string | — | **yes** | Azure Blob Storage account name |
| `blob_storage_credential_type` | string | `"default_azure_credential"` | no | Credential type for accessing Azure Blob Storage. Options: `default_azure_credential`, `azure_key_credential`. |
| `blob_storage_account_key` | string | — | no | Azure Blob Storage account key (if using azure_key_credential credential type) |
| `blob_container_name` | string | — | **yes** | Azure Blob Storage container name to scan |
| `discover_mode` | string | `"files"` | no | Discovery mode: 'files' returns one Content per blob (default), 'virtual_folders' returns one Content per unique immediate subfolder under the prefix. Options: `files`, `virtual_folders`. |
| `prefix_from_input_field` | string | — | no | Dot-separated field path in incoming Content's data to use as dynamic prefix (e.g., 'folder_prefix'). Overrides static prefix setting when set. |
| `prefix` | string | — | no | Blob path prefix filter (e.g., 'documents/2024/'). Empty means root. |
| `file_extensions` | array | — | no | File extensions to include, as a list or comma-separated text (e.g., '.pdf,.docx,.txt'); case-insensitive, spaces ignored. Empty means all files. |
| `max_depth` | integer | `0` | no | Maximum folder depth to traverse (0 = unlimited). Minimum: 0. |
| `max_results` | integer | `0` | no | Maximum number of blobs to return after filtering and sorting (0 = unlimited). Minimum: 0. |
| `batch_size` | integer | `100` | no | Number of blobs to fetch per batch. Minimum: 1. |
| `include_metadata` | boolean | `true` | no | Include blob metadata in content data |
| `sort_by` | string | `"name"` | no | Sort results by field across the whole listing. 'name' ascending streams batches as the listing arrives; other orders list the whole prefix before the first batch. Options: `name`, `last_modified`, `size`. |
| `sort_ascending` | boolean | `true` | no | Sort in ascending order |
| `min_size_bytes` | integer | `0` | no | Minimum file size in bytes (0 = no minimum). Minimum: 0. |
| `max_size_bytes` | integer | `0` | no | Maximum file size in bytes (0 = no maximum). Minimum: 0. |
| `polling_interval_seconds` | integer | — | no | Seconds between vault crawls for new blobs. When not set, the worker uses its DEFAULT_POLLING_INTERVAL_SECONDS setting (60 seconds in a ContentFlow deployment). Range: 1–86400. |
| `modified_after` | string | — | no | Only include files modified after this date (ISO format, e.g., '2025-01-01T00:00:00') |
| `modified_before` | string | — | no | Only include files modified before this date (ISO format, e.g., '2025-12-31T23:59:59') |

**Azure prerequisites:** the workload identity needs **Storage Blob Data Reader** (or Contributor) on the account or container. A ContentFlow deployment already grants Storage Blob Data Contributor on its own storage account; for a customer-owned account, assign the role and, in private mode, make the account reachable through a private endpoint from the workload VNet. The endpoint is built as `https://<account>.blob.core.windows.net` (Azure public cloud).

**Example — scheduled vault pipeline**

```yaml
pipeline:
  name: invoice-intake
  description: Discover new invoices every 15 minutes and extract them
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        prefix: "invoices/"
        file_extensions: ".pdf,.tif,.jpg"
        max_size_bytes: 52428800
        sort_by: last_modified
        sort_ascending: false
        polling_interval_seconds: 900
    - id: retrieve
      type: azure_blob_content_retriever
      settings:
        temp_folder: /tmp/contentflow
    - id: extract
      type: azure_content_understanding_extractor
      settings:
        analyzer_id: prebuilt-invoice
  execution_sequence: [discover, retrieve, extract]
```

**Example — one item per sub-folder (document sets)**

```yaml
pipeline:
  name: list-application-folders
  executors:
    - id: list_folders
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: applications
        prefix: "2025/"
        discover_mode: virtual_folders
  execution_sequence: [list_folders]
```

**Notes and gotchas**

- **Worker behaviour.** For vault pipelines the source worker picks the *first* executor whose catalog category is `input`, requires it to be an `InputExecutor` (only this executor qualifies), calls its `crawl()` with the last successful checkpoint, and queues the discovered items. Only blobs modified after the checkpoint are emitted. The processing worker then removes the discovery step from the pipeline and runs the remaining steps on each queued batch. See [Worker and vaults](../10-worker-and-vaults.md).
- **Polling interval.** The worker reads `polling_interval_seconds` directly from the YAML; the catalog sets no default. If you omit it, the worker's `DEFAULT_POLLING_INTERVAL_SECONDS` applies (`60` in a standard deployment).
- **API and library runs** call `process_input()`, which lists the whole container/prefix with no checkpoint. Use `max_results` to bound the batch.
- **`file_extensions`** takes a YAML list or comma-separated text; spaces around items are ignored, a missing leading dot is added and matching is case-insensitive.
- **Sorting and `max_results`.** Results are sorted across the whole listing and `max_results` keeps the first N items after filtering and sorting — `sort_by: last_modified`, `sort_ascending: false`, `max_results: 50` returns the 50 newest matching blobs. `sort_by: name` ascending (the default) streams batches as listing pages arrive; any other order lists the whole prefix (blob names and properties only) before the first batch is emitted, so prefer the default for very large containers.
- **`max_depth`** counts `/` separators below the prefix; `0` means unlimited.
- **`modified_after` / `modified_before`** take ISO 8601 strings; values without a time zone are treated as UTC.
- **`prefix_from_input_field`** replaces the configured prefix for the remainder of the run when the field resolves.

## Azure Blob Content Retriever (`azure_blob_content_retriever`)

**Type:** `azure_blob_content_retriever` · **Catalog category:** `input` · **Class:** `AzureBlobContentRetrieverExecutor` (ParallelExecutor) · **Source:** [azure_blob_content_retriever.py](../../contentflow-lib/contentflow/executors/azure_blob_content_retriever.py)

Downloads each item's blob and writes it to a local temp file (default) and/or into `data.content` as bytes. The storage account is taken from each item's `id.source_name`, which `azure_blob_input_discovery` sets.

**When to use:** directly after `azure_blob_input_discovery`. For API-triggered runs with caller-supplied blob references, prefer [`content_retriever`](#content-retriever-content_retriever).

**Reads:** `id.source_type` (must be `azure_blob`), `id.source_name` (storage account name; if empty, parsed from `id.canonical_id`), `id.container`, `id.path`, `id.canonical_id`.

**Writes:**

| Field | When |
|---|---|
| `data.temp_file_path` | `use_temp_file_for_content: true` — `<temp_folder>/<random prefix>_<blob path with / replaced by _>`, deleted when the run ends |
| `data.content` (bytes) | `include_content_bytes_as_field: true` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `include_content_bytes_as_field` | boolean | `false` | no | Include retrieved content as bytes in document data |
| `use_temp_file_for_content` | boolean | `true` | no | Save content to temporary file and provide file path |
| `temp_folder` | string | — | no | Folder for downloaded content. Default: <system temp dir>/contentflow (/tmp/contentflow in the containers). Files get unique names and are deleted when the pipeline run ends unless Cleanup Temp Files is off. |
| `cleanup_temp_files` | boolean | `true` | no | Delete the downloaded temporary files when the pipeline run ends |

**Azure prerequisites:** **Storage Blob Data Reader** on each account referenced by the items. Authentication is always `default_azure_credential` (the workload's managed identity); this executor has no key option.

**Example**

```yaml
pipeline:
  name: discover-and-download
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: contracts
        file_extensions: ".docx"
    - id: retrieve
      type: azure_blob_content_retriever
      settings:
        temp_folder: /tmp/contentflow
        max_concurrent: 5
    - id: extract
      type: word_extractor
  execution_sequence: [discover, retrieve, extract]
```

**Notes and gotchas**

- Items created by the API's execute endpoint carry `id.source_name: request` unless the caller sets it, so this executor would try to reach a storage account called `request`. Supply `id.source_name: <storage-account>` in the request or use `content_retriever`.
- `include_content_bytes_as_field` keeps whole files in memory and in the item; prefer temp files and let extractors read `temp_file_path`.
- Errors per item follow the [error-handling rules](../07-executor-reference.md#error-handling-and-retries): with the catalog default `fail_pipeline_on_error: true`, one missing blob fails the run.

## Content Retriever (`content_retriever`)

**Type:** `content_retriever` · **Catalog category:** `input` · **Class:** `ContentRetrieverExecutor` (ParallelExecutor) · **Source:** [content_retriever.py](../../contentflow-lib/contentflow/executors/content_retriever.py)

Retrieves content for each item from either the local file system (`id.source_type: local_file`) or a storage account configured on the executor (`id.source_type: azure_blob`), and records basic source metadata.

**When to use:** API-triggered pipelines that receive blob references in the request body, and local development with files on disk.

**Reads:** `id.source_type`, `id.path`; `id.container` (falls back to `blob_container_name`); `id.canonical_id` and `id.source_name` must be non-empty.

**Writes:**

| Field | Content |
|---|---|
| `data.temp_file_path` | local copy (when `use_temp_file_for_content`) |
| `data.content` | bytes (when `include_content_bytes_as_field`) |
| `data.metadata` | local files: `source: local_file`, `path`, `size`, `modified`; blobs: `source: blob`, `container`, `path`, `size` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `include_content_bytes_as_field` | boolean | `false` | no | Include retrieved content as bytes in document data |
| `use_temp_file_for_content` | boolean | `true` | no | Save content to temporary file and provide file path |
| `temp_folder` | string | — | no | Folder for downloaded content. Default: <system temp dir>/contentflow (/tmp/contentflow in the containers). Files get unique names and are deleted when the pipeline run ends unless Cleanup Temp Files is off. |
| `cleanup_temp_files` | boolean | `true` | no | Delete the downloaded temporary files when the pipeline run ends |
| `blob_storage_account` | string | — | no | Azure Blob Storage account name |
| `blob_storage_account_credential_type` | string | `"default_azure_credential"` | no | Credential type for accessing Azure Blob Storage. Options: `default_azure_credential`, `azure_key_credential`. |
| `blob_storage_account_key` | string | — | no | Azure Blob Storage account key (if using azure_key_credential credential type) |
| `blob_container_name` | string | — | no | Azure Blob Storage container name |

**Azure prerequisites:** **Storage Blob Data Reader** on `blob_storage_account` when retrieving blobs with `default_azure_credential`. With `azure_key_credential`, `blob_storage_account_key` must be a secret reference (`${keyvault:<secret-name>}`).

**Example — API-triggered extraction**

```yaml
pipeline:
  name: on-demand-extraction
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
  execution_sequence: [retrieve, extract]
```

Request body for `POST /api/pipelines/{id}/execute` (see [API reference](../09-api-reference.md)):

```json
{
  "inputs": {
    "content": [
      { "id": { "source_type": "azure_blob", "container": "<documents-container>", "path": "invoices/2025/inv-001.pdf" } }
    ]
  }
}
```

**Example — local files (library run)**

```python
from contentflow.models import Content, ContentIdentifier

item = Content(id=ContentIdentifier(
    canonical_id="sample.pdf", unique_id="sample.pdf",
    source_name="local", source_type="local_file",
    path="contentflow-lib/samples/99-assets/sample.pdf", filename="sample.pdf"))
```

**Notes and gotchas**

- The hosted API only accepts `azure_blob` items from allow-listed containers by default (`EXECUTION_ALLOWED_CONTENT_SOURCE_TYPES`, `EXECUTION_ALLOWED_CONTAINERS`) and rejects path- or URL-like keys in caller-supplied `data`, so callers cannot point the retriever at arbitrary files or hosts. See [Configuration reference](../12-configuration-reference.md).
- The credential setting is named `blob_storage_account_credential_type` here but `blob_storage_credential_type` in `azure_blob_input_discovery`.
- `data.metadata` contains the local path for `local_file` items; drop it with [`field_selector`](transformation.md#field-selector-field_selector) before writing outputs if paths are sensitive.

## Web Scraper (`web_scraper`)

**Type:** `web_scraper` · **Catalog category:** `input` · **Class:** `WebScrapingExecutor` (BaseExecutor) · **Source:** [web_scraping_executor.py](../../contentflow-lib/contentflow/executors/web_scraping_executor.py)

Crawls pages with headless Chromium (Playwright), optionally following links, and returns one new item per page with selector-based field extraction, optional HTML and screenshots.

**When to use:** competitive or regulatory monitoring, knowledge-base ingestion from public sites, and demos that need live content without blob setup.

**Reads:** `start_urls` (comma-separated) plus `data.url` or `data.source_url` of incoming items, de-duplicated.

**Writes:** a new list (incoming items are not passed through). For each page:

| Field | Content |
|---|---|
| `id.canonical_id` | page URL |
| `id.unique_id` | SHA-1 of URL plus timestamp (changes every run — use `canonical_id` as a stable key) |
| `id.source_name` / `id.source_type` | `web_scraper` / `webpage` |
| `data.<output_field>` | `url`, `title`, `links` (only when `follow_links`), `extracted_fields` (one entry per selector), `timestamp`, `html` (when `include_html`), `screenshot_base64` or `screenshot_path` |
| `summary_data` | `extraction_status`, `url`, `pages_scraped` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `start_urls` | array | — | **yes** | URLs to start scraping from, as a list or comma-separated text |
| `link_patterns` | array | — | no | URL patterns that followed links must match, as a list or comma-separated text; '*' matches any characters and a pattern without '*' must match the whole URL |
| `selectors` | string | `"{"title": "title", "body": "body"}"` | no | Field names mapped to CSS/XPath selectors (a YAML mapping or JSON text); append @attr to read an attribute |
| `render_js` | boolean | `true` | no | Wait for client-side JavaScript rendering: after the DOM loads, wait up to 15 seconds for network idle before extracting |
| `follow_links` | boolean | `false` | no | Whether to follow links matching the pattern |
| `max_depth` | integer | `1` | no | Maximum crawl depth. Range: 0–10. |
| `rate_limit` | number | `1.0` | no | Requests per second (approximate). Range: 0.1–10.0. |
| `max_pages` | integer | `100` | no | Maximum number of pages to scrape. Range: 1–1000. |
| `wait_for_selector` | string | — | no | Specific selector to wait for before extracting |
| `include_html` | boolean | `false` | no | Include full HTML in output |
| `user_agent` | string | — | no | Custom User-Agent string |
| `screenshot_enabled` | boolean | `false` | no | Capture a screenshot for each scraped page |
| `screenshot_full_page` | boolean | `true` | no | Capture the full page instead of just the viewport |
| `screenshot_selector` | string | — | no | Optional selector to capture a specific element instead of the full page |
| `screenshot_type` | string | `"png"` | no | Image format for screenshots. Options: `png`, `jpeg`. |
| `screenshot_quality` | integer | — | no | Quality (1-100) for JPEG screenshots. Range: 1–100. |
| `screenshot_save_to_file` | boolean | `false` | no | Save screenshots to local files instead of embedding as base64 |
| `screenshot_output_dir` | string | `"./screenshots"` | no | Directory to save screenshot files |
| `screenshot_filename_template` | string | `"{timestamp}_{index}.{ext}"` | no | Template for screenshot filenames (supports {timestamp}, {index}, {ext}, {url}) |
| `output_field` | string | `"web_scraping_output"` | no | Field name for extracted data in the output |

**Prerequisites:** the runtime needs a Chromium build for Playwright. The library installs the `playwright` package, but the stock API and worker Dockerfiles do not download browsers; add `RUN playwright install --with-deps chromium` (before switching to the non-root user) to the image that runs scraping pipelines. The container also needs outbound HTTPS to the target sites; in private mode allow them through your egress firewall.

**Example — crawl a news section and summarise each article**

```yaml
pipeline:
  name: product-news-monitor
  executors:
    - id: scrape
      type: web_scraper
      settings:
        start_urls: "https://www.contoso.com/news"
        follow_links: true
        link_patterns: "https://www.contoso.com/news/*"
        max_depth: 1
        max_pages: 25
        rate_limit: 0.5
        wait_for_selector: "article"
        selectors: |-
          {"headline": "h1", "body": "article", "published": "time@datetime"}
    - id: summarize
      type: text_summarizer
      settings:
        input_field: web_scraping_output.extracted_fields.body
        summary_length: brief
  execution_sequence: [scrape, summarize]
```

To let callers choose the URL at run time, declare a parameter: `start_urls: "${inputs.start_url}"` and pass `"parameters": {"start_url": "https://..."}` in the execute request (caller `data` cannot contain URL-like keys).

**Notes and gotchas**

- `render_js: true` (default) waits, after the DOM has loaded, up to 15 seconds for network idle so client-side rendered content is present; pages that never go idle are extracted as they are, with a warning. `render_js: false` extracts as soon as the DOM is loaded. `wait_for_selector` additionally waits (up to 10 seconds) for a specific element.
- `start_urls` and `link_patterns` take a YAML list or comma-separated text. In `link_patterns`, `*` matches any characters and a pattern without `*` must match the whole URL. Start URLs are always scraped.
- `selectors` takes a YAML mapping or JSON text.
- Selectors return the text content of the first match; append `@attr` to read an attribute (`"a.download@href"`).
- An error on any page raises and stops the crawl; there is no per-page skip.
- When `user_agent` is empty, Playwright's default user agent is used.
- `screenshot_save_to_file` writes to the container's local disk; prefer base64 or write the item to Blob Storage.
- The executor does not read `robots.txt`. Confirm the customer has the right to crawl the target site.
- Do not use `web_scraper` as the first step of a vault pipeline: the worker requires an `InputExecutor` and will record a failed execution.
