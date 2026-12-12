# Document-set executors

Document sets let a pipeline reason across several related documents at once — four quarterly reports, the application form, certificate and financial statement of one loan application, or two versions of a contract. Items are tagged as members of a set, processed individually, consolidated into one item per set, and then analysed with deterministic aggregation or an LLM comparison.

Back to the [executor reference](../07-executor-reference.md) · Related: [Solution scenarios](../15-solution-scenarios.md) · [Pipeline authoring](../06-pipeline-authoring.md)

**Contents**

- [How document sets flow](#how-document-sets-flow)
- [Document Set Initializer (`document_set_initializer`)](#document-set-initializer-document_set_initializer)
- [Document Set Collector (`document_set_collector`)](#document-set-collector-document_set_collector)
- [Cross-Document Field Aggregator (`cross_document_field_aggregator`)](#cross-document-field-aggregator-cross_document_field_aggregator)
- [Cross-Document Comparison (`cross_document_comparison`)](#cross-document-comparison-cross_document_comparison)

## How document sets flow

```mermaid
flowchart LR
    A[Retrieve N files] --> B[document_set_initializer<br/>tag set id, role, order]
    B --> C[Per-document steps<br/>extract, AI, for_each_content]
    C --> D[document_set_collector<br/>1 item per set]
    D --> E[cross_document_field_aggregator<br/>sum, avg, delta, trend]
    D --> F[cross_document_comparison<br/>LLM analysis]
```

The initializer stamps `summary_data.document_set_id`, `document_set_name`, `document_set_role`, `document_set_order` and `document_set_total` on every item. The collector groups by `document_set_id`, checks completeness, orders by `document_set_order` and emits one item whose `data.document_set` holds the members:

```json
{
  "document_set": {
    "set_id": "6f0c…",
    "set_name": "FY2024 quarterly reports",
    "total_documents": 4,
    "collected_at": "2025-06-30T10:15:02",
    "documents": [
      { "role": "Q1_2024", "order": 0, "canonical_id": "…", "unique_id": "…", "filename": "Q1_Financial_Report_2024.txt",
        "path": "…", "data": { "…collected fields…": "…" }, "summary_data": { "…": "…" } }
    ]
  }
}
```

Cross-document executors address member values with paths relative to each entry in `documents`, for example `data.financial_metrics.revenue` or `summary_data.pages_processed`.

## Document Set Initializer (`document_set_initializer`)

**Type:** `document_set_initializer` · **Catalog category:** `document_set` · **Class:** `DocumentSetInitializerExecutor` (BaseExecutor) · **Source:** [document_set_initializer.py](../../contentflow-lib/contentflow/executors/document_set_initializer.py)

Treats the whole incoming list as **one** document set, orders it, assigns a role to each member and stamps the set metadata.

**Reads:** `id.filename` (or `id.path`/`id.canonical_id`) for ordering and roles; `id.metadata.last_modified` for `last_modified` ordering; `role_field` from `id.metadata` or, when prefixed with `data.`, from `data`.

**Writes:** `summary_data.document_set_id`, `document_set_name` (default `document_set_<first 8 chars of id>`), `document_set_role`, `document_set_order` (0-based), `document_set_total`; a `completed` log entry per item. Returns the items in set order.

**Ordering strategies:** `filename_alpha` (case-insensitive name), `filename_numeric` (numbers in the name), `last_modified`, `input_order`, `explicit_mapping` (position of the first `role_mapping` key contained in the filename; unmatched last). **Role resolution:** `role_field` value → first `role_mapping` key contained in the filename (case-insensitive) → filename without extension.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `set_id` | string | — | no | Explicit set ID. If not provided, a UUID will be auto-generated. |
| `set_name` | string | — | no | Human-readable name for the document set |
| `ordering_strategy` | string | `"filename_alpha"` | no | How to determine document order within the set. Options: `filename_alpha`, `filename_numeric`, `explicit_mapping`, `last_modified`, `input_order`. |
| `role_field` | string | — | no | Metadata field or path to extract role from. If not set, uses filename stem or role_mapping. |
| `role_mapping` | object | — | no | Explicit mapping of filename patterns to role labels. Example: {"Q1": "Q1_2024", "Q2": "Q2_2024"} |
| `validate_set_size` | integer | `0` | no | Expected number of documents in the set. 0 = no validation. Minimum: 0. |

**Example — fixed set of quarterly reports** (the initializer settings were verified locally on `samples/99-assets/doc-set`, with local retrieval in place of blob discovery: files supplied in reverse order came out ordered Q1→Q4 with roles `Q1_2024`…`Q4_2024`)

```yaml
pipeline:
  name: quarterly-set
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: finance
        prefix: "reports/fy2024/"
    - id: retrieve
      type: azure_blob_content_retriever
      settings:
        temp_folder: /tmp/contentflow
    - id: init_set
      type: document_set_initializer
      settings:
        set_id: fy2024-quarterly
        set_name: FY2024 quarterly reports
        ordering_strategy: explicit_mapping
        role_mapping:
          Q1: Q1_2024
          Q2: Q2_2024
          Q3: Q3_2024
          Q4: Q4_2024
        validate_set_size: 4
  execution_sequence: [discover, retrieve, init_set]
```

**Notes and gotchas**

- One run = one set: every item in the input list gets the same `document_set_id`. To process many sets (for example one folder per loan application), run the pipeline once per folder — for instance pass the prefix as `${inputs.<name>}` in an API call — or create sets upstream with a custom executor.
- `validate_set_size` fails the step when the item count differs; with the catalog default `fail_pipeline_on_error: true` the run fails.
- Set `set_id` explicitly when you want deterministic output paths and index keys; otherwise a new UUID is generated every run.

## Document Set Collector (`document_set_collector`)

**Type:** `document_set_collector` · **Catalog category:** `document_set` · **Class:** `DocumentSetCollectorExecutor` (BaseExecutor) · **Source:** [document_set_collector.py](../../contentflow-lib/contentflow/executors/document_set_collector.py)

Groups items by `summary_data.document_set_id` and consolidates each group into one new item (`id.canonical_id` `document_set://<set id>`, `id.source_type` `document_set`). Returns one item when there is one set, a list otherwise. Items without a set id are collected into an auto-generated "ungrouped" set rather than dropped.

**Reads:** the `document_set_*` summary fields and the `data`/`summary_data` fields to collect. **Writes:** `data[output_key]` (structure above), optionally `data.raw_content_list` (full serialised members), and `summary_data.document_set_id`, `document_set_name`, `document_set_total`, `collection_status` (`complete`/`partial`).

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `require_complete_set` | boolean | `true` | no | Fail if the number of collected documents doesn't match the expected total |
| `fields_to_collect` | array | — | no | Data fields to collect from each Content item. Empty means all fields. |
| `summary_fields_to_collect` | array | — | no | Summary fields to collect from each Content item. Empty means all (except document_set_* keys). |
| `output_key` | string | `"document_set"` | no | Key in output Content.data for consolidated set data |
| `include_raw_content_list` | boolean | `false` | no | Include the original Content items serialized under a separate key |

**Example** — a library run over the local sample files (`source_type: local_file` items, so `content_retriever` needs no storage account); in a deployment, start with discovery and retrieval as in the previous example. Verified locally on `samples/99-assets/doc-set`.

```yaml
pipeline:
  name: collect-quarterly-set
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        temp_folder: ./tmp/contentflow
    - id: init_set
      type: document_set_initializer
      settings:
        set_name: FY2024 quarterly reports
        role_mapping:
          Q1: Q1_2024
          Q2: Q2_2024
          Q3: Q3_2024
          Q4: Q4_2024
    - id: collect
      type: document_set_collector
      settings:
        require_complete_set: true
        fields_to_collect: ["metadata"]
        output_key: document_set
  execution_sequence: [retrieve, init_set, collect]
```

**Notes and gotchas**

- Collect **top-level** fields. A nested entry such as `"metadata.size"` is stored under the literal key `"metadata.size"`, which cross-document paths like `data.metadata.size` cannot reach (verified). Collect `"metadata"` and address `data.metadata.size` instead.
- With `require_complete_set: true` (default), a member that was dropped earlier (for example by a failing step) makes the collector fail. Use `false` for best-effort sets and check `collection_status`.
- `include_raw_content_list` can make the item very large; avoid it for big documents.
- The collected item replaces the members; per-document outputs should be written before the collector if you need them.

## Cross-Document Field Aggregator (`cross_document_field_aggregator`)

**Type:** `cross_document_field_aggregator` · **Catalog category:** `document_set` · **Class:** `CrossDocumentFieldAggregatorExecutor` (CrossDocumentExecutor) · **Source:** [cross_document_field_aggregator.py](../../contentflow-lib/contentflow/executors/cross_document_field_aggregator.py)

Deterministic, non-AI calculations over one field across all members of a set, in set order: `sum`, `avg`, `min`, `max`, `count`, `delta` (period-over-period change), `pct_change`, `trend` and `values`.

**Reads:** `data[set_data_key]` (default `document_set`); each aggregation's `field_path` relative to a member entry. Values are converted with `float()`; non-numeric values are skipped with a warning. **Writes:** `data[output_key]` = `type`, `set_id`, `set_name`, `total_documents`, `computed_at`, and `aggregations.<name>` with `field_path`, `document_count` and one key per operation.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `set_data_key` | string | `"document_set"` | no | Key in Content.data for the consolidated set data |
| `output_key` | string | `"field_aggregations"` | no | Key in Content.data for aggregation results |
| `aggregations` | array | — | **yes** | List of aggregation definitions. Each item should have 'field_path' (str), 'operations' (list of: sum, avg, min, max, count, delta, pct_change, trend, values), and optional 'output_key' (str). |

Each entry in `aggregations` has `field_path` (string), `operations` (list) and optional `output_key` (defaults to the last segment of `field_path`).

**Example — growth across four quarters** (library run over the local sample set, aggregating file sizes so that it runs without AI; verified locally)

```yaml
pipeline:
  name: quarterly-trends
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        temp_folder: ./tmp/contentflow
    - id: init_set
      type: document_set_initializer
      settings:
        set_name: FY2024 quarterly reports
        ordering_strategy: filename_alpha
    - id: collect
      type: document_set_collector
      settings:
        fields_to_collect: ["metadata"]
    - id: aggregate
      type: cross_document_field_aggregator
      settings:
        aggregations:
          - field_path: data.metadata.size
            operations: [sum, avg, min, max, delta, pct_change, trend]
            output_key: file_size
  execution_sequence: [retrieve, init_set, collect, aggregate]
```

Result (abridged):

```json
{
  "field_aggregations": {
    "aggregations": {
      "file_size": {
        "field_path": "data.metadata.size", "document_count": 4,
        "sum": 10302.0, "avg": 2575.5, "min": 2342.0, "max": 2937.0,
        "delta": [{ "from": "Q1_Financial_Report_2024", "to": "Q2_Financial_Report_2024", "delta": 151.0 }],
        "pct_change": [{ "from": "Q1_Financial_Report_2024", "to": "Q2_Financial_Report_2024", "pct_change": 6.45 }],
        "trend": { "direction": "increasing", "confidence": 1.0, "overall_change": 595.0, "overall_pct_change": 25.41, "periods_analyzed": 4 }
      }
    }
  }
}
```

In a real pipeline, aggregate business values extracted per document — for example `data.financials.revenue` produced by an `azure_openai_agent` step with a JSON schema, or `data.invoice_fields.InvoiceTotal.valueNumber` from Content Understanding.

**Notes:** `pct_change` is `null` when the previous value is `0`. When no numeric values are found every numeric operation is `null`.

## Cross-Document Comparison (`cross_document_comparison`)

**Type:** `cross_document_comparison` · **Catalog category:** `document_set` · **Class:** `CrossDocumentComparisonExecutor` (CrossDocumentExecutor) · **Source:** [cross_document_comparison.py](../../contentflow-lib/contentflow/executors/cross_document_comparison.py)

Sends the members of a set to an Azure OpenAI chat deployment and asks for a comparison — summary, key findings, comparisons, trends, variances and recommendations — in JSON, markdown or a structured JSON layout.

**Reads:** `data[set_data_key]`; for each member either the fields listed in `comparison_fields` (paths relative to the member, stored under the last path segment) or all collected `data` and `summary_data`. **Writes:** `data[output_key]` = `type: cross_document_comparison`, `set_id`, `set_name`, `documents_compared`, `analysis` (parsed JSON for `json`/`structured`, otherwise text), `output_format`, `generated_at`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `set_data_key` | string | `"document_set"` | no | Key in Content.data for the consolidated set data |
| `output_key` | string | `"cross_document_analysis"` | no | Key in Content.data for comparison analysis results |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | API key for azure_key_credential authentication |
| `comparison_instructions` | string | — | no | Custom prompt/instructions for the AI comparison. Supports multiline. |
| `comparison_fields` | array | — | no | Specific field paths to include in the comparison. If empty, sends all data. |
| `output_format` | string | `"structured"` | no | Desired output format from the LLM. Options: `json`, `markdown`, `structured`. |
| `include_trend_analysis` | boolean | `true` | no | Request period-over-period trend analysis |
| `include_variance_detection` | boolean | `true` | no | Flag significant variances between periods |
| `variance_threshold_pct` | number | `10.0` | no | Percentage change threshold to flag as significant |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. |
| `max_tokens` | integer | — | no | Maximum tokens in AI response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. |
| `max_retries` | integer | `3` | no | Maximum retries on transient errors |

Endpoint, deployment, credential, retry and model-option behaviour are the same as for the [AI analysis executors](ai-analysis.md#how-the-ai-executors-work) (endpoint from `AZURE_OPENAI_ENDPOINT`, deployment from `AZURE_OPENAI_DEPLOYMENT_NAME`, retired models replaced). Same RBAC: **Azure AI User** or **Cognitive Services OpenAI User**.

**Example — quarter-over-quarter commentary**

```yaml
pipeline:
  name: quarterly-comparison
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: init_set
      type: document_set_initializer
      settings:
        set_name: FY2024 quarterly reports
        ordering_strategy: filename_alpha
    - id: each_report
      type: for_each_content
      settings:
        max_concurrent: 4
        steps:
          - id: extract
            type: pdf_extractor
          - id: financials
            type: azure_openai_agent
            settings:
              instructions: |
                Extract the quarter's headline figures as JSON only:
                {"revenue": number, "net_income": number, "headcount": number, "customer_count": number}
              input_field: pdf_output.text
              output_field: financials
              parse_response_as_json: true
    - id: collect
      type: document_set_collector
      settings:
        fields_to_collect: ["financials"]
    - id: compare
      type: cross_document_comparison
      settings:
        comparison_fields: ["data.financials"]
        output_format: structured
        variance_threshold_pct: 5.0
        comparison_instructions: |
          You are a financial analyst preparing a board briefing. Compare the quarters,
          explain the drivers of change and flag anything that needs management attention.
  execution_sequence: [retrieve, init_set, each_report, collect, compare]
```

**Notes and gotchas**

- The whole payload (all members' selected fields) goes into one prompt. Use `comparison_fields` or collect only small fields to stay within the model's context window.
- `comparison_fields` entries are stored under their last path segment, so two paths ending in the same name overwrite each other.
- `retry_backoff_seconds` and `retry_backoff_factor` are not in the catalog for this executor; the code defaults (1 s, ×2) apply.
