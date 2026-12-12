# Pipeline authoring guide

This guide explains how ContentFlow pipelines are defined in YAML, how the engine turns them into an executable
graph, and how to design pipelines that behave predictably in the library, the API and the vault worker. Every
field, default and behavior below was verified against the code in this repository (`contentflow-lib`,
`contentflow-api`, `contentflow-worker`); where older samples or READMEs disagree, this page follows the code.

**Contents**

- [Concepts](#concepts)
- [Where a pipeline runs](#where-a-pipeline-runs)
- [YAML schema](#yaml-schema)
- [Step ordering: `execution_sequence` and `edges`](#step-ordering-execution_sequence-and-edges)
- [Parallel processing: fan-out and fan-in](#parallel-processing-fan-out-and-fan-in)
- [Conditional processing and routing](#conditional-processing-and-routing)
- [Per-item processing: `for_each_content` and sub-pipelines](#per-item-processing-for_each_content-and-sub-pipelines)
- [Document sets](#document-sets)
- [Variables, secrets and placeholders](#variables-secrets-and-placeholders)
- [Error handling, retries and timeouts](#error-handling-retries-and-timeouts)
- [Batching, concurrency and performance](#batching-concurrency-and-performance)
- [Testing pipelines locally](#testing-pipelines-locally)
- [Authoring in the web UI or in YAML](#authoring-in-the-web-ui-or-in-yaml)
- [Governance: revisions, approval and execution](#governance-revisions-approval-and-execution)
- [Best practices and anti-patterns](#best-practices-and-anti-patterns)

---

## Concepts

| Term | Meaning |
|---|---|
| **Pipeline** | A named, declarative graph of executor instances (YAML). The library builds it into a [Microsoft Agent Framework](https://github.com/microsoft/agent-framework) `Workflow` and runs it in *supersteps*: every executor that has received a message runs, then its outputs are delivered to the next executors. |
| **Executor type** | A reusable processing component registered in [`executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml) (`id`, Python `module_path`/`class_name`, `category`, `settings_schema`). See the [executor reference](07-executor-reference.md). |
| **Executor instance** | One step in a pipeline: a unique `id`, the catalog `type`, and instance `settings`. The same type can appear many times with different ids and settings. |
| **Content item** | The unit of work: a `Content` object (Pydantic model in [`models/_content.py`](../contentflow-lib/contentflow/models/_content.py)). Executors receive and emit `Content` or `List[Content]`. |

### The `Content` model

| Field | Type | Purpose |
|---|---|---|
| `id` | `ContentIdentifier` | Identity and location of the item (see below). Treat as immutable unless the executor creates new items (for example a row splitter). |
| `data` | `dict` | Main payload. Extractors, AI executors and mappers write their results here (`pdf_output`, `doc_intell_output`, `chunks`, `summary`, …). |
| `summary_data` | `dict` | Small status and statistics values (`extraction_status`, `chunks_created`, document-set metadata, …). |
| `executor_logs` | `List[ExecutorLogEntry]` | One entry per executor that processed the item: `executor_id`, `start_time`, `end_time`, `status` (`completed`, `failed`, `skipped`, …), `details`, `errors`. |

`ContentIdentifier` fields: `canonical_id` (required), `unique_id` (required), `source_name`, `source_type`
(`azure_blob`, `local_file`, …), `container`, `path`, `filename`, `metadata` (dict).

`Content.get_status()` derives an item status from its logs: `failed` if any log entry failed, `completed` if all
are completed or skipped, `pending` otherwise. Use it to find items that failed without failing the run (see
[error handling](#error-handling-retries-and-timeouts)).

### Executor categories

The catalog `category` drives the web UI palette and, for `input`, the vault worker's behavior.

| Category | Examples | Notes |
|---|---|---|
| `input` | `azure_blob_input_discovery`, `azure_blob_content_retriever`, `content_retriever`, `web_scraper` | Only `azure_blob_input_discovery` is an `InputExecutor` (implements `crawl()`); the others are ordinary executors that happen to be categorised as input. |
| `extract` | `azure_document_intelligence_extractor`, `azure_content_understanding_extractor`, `pdf_extractor`, `word_extractor`, `powerpoint_extractor`, `excel_extractor`, `csv_extractor` | |
| `transform` | `recursive_text_chunker`, `table_row_splitter`, `field_mapper`, `field_selector`, `fan_in_aggregator`, `gptrag_search_index_document_generator`, `cosmos_db_lookup` | |
| `analyse` | `azure_openai_agent`, `azure_openai_embeddings`, `text_summarizer`, `entity_extractor`, `sentiment_analyser`, `content_classifier`, `pii_detector`, `keyword_extractor`, `language_detector`, `content_translator` | |
| `output` | `azure_blob_output`, `ai_search_index_output` | |
| `document_set` | `document_set_initializer`, `document_set_collector`, `cross_document_field_aggregator`, `cross_document_comparison` | |
| `control_flow` / `pipeline` / `Utility` | `for_each_content`, `subpipeline`, `pass_through` | |

---

## Where a pipeline runs

The same YAML can be executed by three hosts. They differ in what they feed into the first executor and in which
YAML forms and placeholders they support.

```mermaid
flowchart LR
    subgraph Library["Library (local dev, tests)"]
        L1["PipelineExecutor.from_config_file()<br/>or from_pipeline_definition_dict()"] --> L2["execute(content) / execute_stream(content)"]
    end
    subgraph API["API execution (POST /api/pipelines/{id}/execute)"]
        A1["Approved revision snapshot"] --> A2["Fill ${inputs.*} and ${execution.*}"] --> A3["Durable runner runs the whole graph<br/>input = inputs.content (azure_blob items)"] --> A4["Events, outputs, result.json artifact"]
    end
    subgraph Vault["Vault processing (worker)"]
        W1["Source worker: first executor whose catalog category is input<br/>must be an InputExecutor; crawl(checkpoint)"] --> W2["One queue task per discovered batch"] --> W3["Content worker: removes that input executor<br/>and runs the rest of the graph on the batch"]
    end
```

| Aspect | Library | API execution | Vault worker |
|---|---|---|---|
| YAML forms | `pipeline:` and/or `pipelines:` (file), a definition dict or a whole parsed document | `pipeline:`, `pipelines:` (matched by pipeline name, or the only entry) or a bare definition | Same as the API; the whole document is passed to the library |
| Definition used | The file you load | The **approved** revision (when `PIPELINE_APPROVAL_REQUIRED=true`, the default) | The **approved** revision when approval is required (pipelines without one, or disabled pipelines, are skipped) |
| Workflow input | Whatever you pass to `execute()` | `inputs.content` (list; `azure_blob` items in allowlisted containers only) | A batch of items discovered by the input executor |
| Input executors | Run like any other step | Run like any other step (for example `azure_blob_input_discovery` lists blobs itself) | The first `input`-category executor runs as a crawler; it is removed before the batch is processed |
| `${inputs.*}` | Not substituted | Substituted | Not available — such a pipeline fails with a clear error |
| `${execution.*}` | Filled with a new UUID per `execute()` call (or your `execution_id`) and the pipeline name | Substituted (execution id, pipeline id) | `${execution.id}` (vault execution id) and `${execution.pipeline_id}` substituted |
| `subpipeline` | Supported (`subpipelines:`, inline, other pipelines of the document) | Supported, plus saved pipelines referenced by `pipeline_id` | Supported, plus saved pipelines referenced by `pipeline_id` |

Details of discovery, checkpoints and queueing are in [Worker and vaults](10-worker-and-vaults.md); the execution
contract is in the [API reference](09-api-reference.md).

> [!IMPORTANT]
> For vault pipelines, put `azure_blob_input_discovery` **before** any other `input`-category executor. The worker
> picks the *first* executor whose catalog category is `input` and fails the run if it is not an `InputExecutor`
> (for example `content_retriever` or `web_scraper`). Pair it with `azure_blob_content_retriever`, which downloads
> the discovered blobs.

---

## YAML schema

### Document forms

<!-- validate:skip -->
```yaml
# Form 1 (recommended): one pipeline per document. Works in every host.
pipeline:
  name: my-pipeline
  executors: [...]
  execution_sequence: [...]
```

<!-- validate:skip -->
```yaml
# Form 2: several pipelines in one document (library runs and sub-pipeline libraries).
pipelines:
  - name: per-document
    executors: [...]
    execution_sequence: [...]
  - name: main
    executors: [...]
    execution_sequence: [...]
```

The library's `PipelineFactory.from_config_file()` reads `pipelines:` and/or `pipeline:` (both may be present).
Without an explicit pipeline name it runs the `pipeline:` entry, the only pipeline, or the only pipeline that no
other pipeline uses as a sub-pipeline. The API stores the YAML exactly as authored and, at execution time, picks the
definition whose `name` matches the pipeline's name (or the only entry). Prefer Form 1 for anything you deploy and
put sub-pipelines under its `subpipelines:` key.

### Pipeline fields

| Field | Type | Required | Description |
|---|---|---|---|
| `name` | string | Yes | Pipeline name. The library looks pipelines up by this name. |
| `description` | string | No | Free text (shown in the UI). |
| `executors` | list | Yes | Executor instances (non-empty; the API rejects a definition without executors). |
| `execution_sequence` | list of ids | One of these (optional for a single-executor pipeline) | Linear order. Each id is connected to the next. A pipeline with exactly one executor may omit both `execution_sequence` and `edges`. |
| `edges` | list | One of these | Graph edges (sequential, parallel fan-out, join fan-in, conditional). **If `edges` is present it is used and `execution_sequence` is ignored** (except to choose the start executor when several qualify). |
| `subpipelines` | list | No | Pipeline definitions (`name`, `executors`, `execution_sequence`/`edges`) that `subpipeline` steps of this pipeline can call. See [`subpipeline`](#subpipeline). |

Unknown pipeline-level keys are ignored. The legacy keys used by some older samples (`workflows:`,
`subworkflows:`, `connectors:`, `workflow.steps`) are **not** read by the current engine.

### Executor fields

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | Yes | Instance id, unique within the pipeline. Appears in events, logs and `executor_logs`. A duplicate id silently replaces the earlier definition. |
| `type` | string | Yes | Catalog `id` (for example `pdf_extractor`); `sub-pipeline` is accepted as an alias of `subpipeline`. Unknown types fail pipeline creation: `Executor '<id>': type '<type>' not found in registry`. |
| `settings` | mapping | No | Instance settings, validated against the catalog `settings_schema`. |
| `name`, `description`, `position` | — | No | Written by the web UI for display; ignored by the engine. |

Any other key at executor level is ignored. In particular `debug_mode: true` next to `type` (as in several older
samples) has no effect; it must be inside `settings`.

### Settings common to all executors

| Setting | Type | Catalog default | Behavior |
|---|---|---|---|
| `enabled` | boolean | `true` | `false` **bypasses** the executor at build time: its predecessors are connected to its successors. See the note below. |
| `condition` | string | `null` | Per-item filter; non-matching items pass through unchanged. See [conditional processing](#conditional-processing-and-routing). |
| `fail_pipeline_on_error` | boolean | `true` for almost every executor (`false` for `for_each_content` and `cosmos_db_lookup`); also `true` in code | `true`: an exception fails the whole run. `false`: the input passes through and failures are recorded on the items. |
| `debug_mode` | boolean | `false` | Verbose `DEBUG` logging for the executor. |

Executors built on `ParallelExecutor` (most extractors, AI executors, chunker, retrievers, outputs) add:

| Setting | Type | Catalog default | Behavior |
|---|---|---|---|
| `max_concurrent` | integer | 3 (varies by executor) | Items processed concurrently inside this executor. `1` processes sequentially. |
| `timeout_secs` | integer/number | 300 (varies) | Timeout per item. A timeout is handled like any other item error. |
| `continue_on_error` | boolean | `true` | `true`: after an item fails, the other items are still processed (the failed item keeps its data and gets a `failed` log entry). `false`: items not yet started are skipped and the step fails. Whether the run fails is decided by `fail_pipeline_on_error` ([error handling](#error-handling-retries-and-timeouts)). |

> [!NOTE]
> **Disabled steps are bypassed.** In `execution_sequence: [a, b, c]` disabling `b` runs `a → c`; disabling `a` makes
> `b` the start. In `edges`, every predecessor of a disabled step is connected to each of its successors (edge
> conditions are combined with `and`); a disabled join member is replaced by its predecessor. A disabled executor is
> not created, so it may lack required settings. Where a graph shape cannot be reconnected — a disabled join target
> followed by a fan-out, or a disabled start executor with several or conditional successors — the step stays in
> place as a pass-through and a warning is logged.

### How settings are validated

When an executor is created from the catalog, `ExecutorConfig.validate_settings()`:

1. Raises if a setting marked `required: true` is missing — **even if the catalog also defines a default**
   (for example `doc_intelligence_endpoint`, or `input_field`/`output_field` on `azure_openai_embeddings`).
2. Applies catalog defaults for settings you omit (this is why `fail_pipeline_on_error` is `true` by default).
3. Coerces types: `integer`/`number` from strings, `boolean` from `"true"/"1"/"yes"`, and numbers or booleans to
   text for `string` settings. YAML lists and mappings are kept as they are. List settings (catalog type `array`,
   for example `file_extensions`, `entity_types`, `pii_types`, `start_urls`, `categories`, `separators`) accept a
   YAML list **or** comma-separated text (what the web UI's text fields store); mapping settings (`mappings`,
   `selectors`, `content_to_index_mappings`, `field_mappings`) accept a YAML mapping **or** JSON text. String
   values are trimmed, except separators and delimiters, which keep whitespace and interpret `\n`, `\t`, `\r` and
   `\\` typed as text ([executor reference](07-executor-reference.md#how-settings-are-resolved)).
4. Checks `min`/`max`; checks `options` only for required settings.
5. Passes **unknown settings through** without error — a misspelt key is silently ignored at run time.
   `PipelineFactory.validate_pipeline_executors()` reports them as warnings; validate YAML before you save it (see
   [testing](#testing-pipelines-locally)).

---

## Step ordering: `execution_sequence` and `edges`

### `execution_sequence`

```yaml
pipeline:
  name: local-pdf-chunking
  description: Extract text from PDFs with PyMuPDF and split it into chunks
  executors:
    - id: get_content
      type: content_retriever
    - id: extract_pdf
      type: pdf_extractor
      settings:
        extract_images: false
    - id: chunk
      type: recursive_text_chunker
      settings:
        input_field: pdf_output.text
        chunk_size: 800
        chunk_overlap: 100
  execution_sequence: [get_content, extract_pdf, chunk]
```

The first id is the start executor; each id is connected to the next. Use it for linear pipelines.

### `edges`

| Edge | YAML | Effect |
|---|---|---|
| Sequential (default) | `{from: a, to: b}` or `type: sequential` | `a` sends its output to `b`. |
| Parallel fan-out | `{from: a, to: [b, c], type: parallel}` | `a`'s output goes to `b` and `c`, which run concurrently. |
| Join fan-in | `{from: [b, c], to: d, type: join}` | `d` runs once, after all sources, with the list of their outputs. Use `fan_in_aggregator` as `d`. |
| Conditional | `{from: a, to: [{target: b, condition: "..."}, {target: c, default: true}]}` or `{from: a, to: b, condition: "..."}` (`type: conditional` optional) | Each item goes only to the targets whose condition matches; a `default` target gets the items that match none. See [conditional edges](#conditional-edges). |

Rules verified against `PipelineFactory`:

- The start executor is the one that never appears as a target. Exactly one entry point is supported; with
  several candidates the first one in `execution_sequence` (or in `executors`) is used and a warning is logged.
- A list in `to` is a fan-out and a list in `from` a join, so `type` can be omitted; an explicit
  `type: sequential` with a list in `to` fails the build. Conditions are not supported on join edges.
- An unknown `type` fails the build (*unknown edge type 'x'. Supported types: sequential, parallel, join,
  conditional*), and so does an invalid condition.
- `wait_strategy` and `description` on edges are accepted (the UI writes `wait_strategy: all`) but are
  informational; a join always waits for all sources.
- Edges that reference an executor id that is not defined are skipped with a warning; edges to disabled
  executors are reconnected (see [the note on `enabled`](#settings-common-to-all-executors)).

---

## Parallel processing: fan-out and fan-in

ContentFlow parallelises at three levels:

1. **Inside an executor** — `ParallelExecutor`-based executors process up to `max_concurrent` items at once.
2. **Across branches** — a parallel edge runs independent executors on the same items concurrently.
3. **Per item through several steps** — [`for_each_content`](#for_each_content-recommended) runs a chain of
   steps for up to `max_concurrent` items at once.

The following pipeline routes PDFs and spreadsheets to different extractors, merges the branches and chunks the
result. It runs locally without Azure (verified with `sample.pdf` and `sample.xlsx` from
`contentflow-lib/samples/99-assets`).

```yaml
pipeline:
  name: multi-format-local
  executors:
    - id: get_content
      type: content_retriever
    - id: extract_pdf
      type: pdf_extractor
      settings:
        condition: "id.filename ends_with '.pdf'"
    - id: extract_excel
      type: excel_extractor
      settings:
        condition: "id.filename ends_with '.xlsx'"
    - id: merge
      type: fan_in_aggregator
    - id: normalise
      type: field_mapper
      settings:
        mappings: |
          {"pdf_output.text": "text", "excel_output.text": "text"}
        copy_mode: copy
        fail_on_missing_source: false
    - id: chunk
      type: recursive_text_chunker
      settings:
        input_field: text
        chunk_size: 800
  edges:
    - from: get_content
      to: [extract_pdf, extract_excel]
      type: parallel
    - from: [extract_pdf, extract_excel]
      to: merge
      type: join
    - from: merge
      to: normalise
    - from: normalise
      to: chunk
```

```mermaid
flowchart LR
    get_content --> extract_pdf & extract_excel
    extract_pdf & extract_excel --> merge[fan_in_aggregator] --> normalise[field_mapper] --> chunk[recursive_text_chunker]
```

Fan-in rules (verified):

- **Join into `fan_in_aggregator`.** It merges the branch outputs by `id.canonical_id`: for each top-level key in
  `data` and `summary_data` the first value seen wins; `executor_logs` come from the first copy. A different join
  target (for example `pass_through`) is never invoked with a list of lists, so the steps after it do not run.
- **Execute with a list.** `fan_in_aggregator` handles `List[List[Content]]`. If the pipeline is started with a
  single `Content`, the join fails (`This method is not implemented…`). The API and worker always pass lists;
  in local tests call `execute([item])`, not `execute(item)`.
- **Write to distinct output fields in each branch.** Branches may operate on the same in-memory objects, and
  the merge keeps only one value per key.
- **End the graph in one sink.** `execute()` returns the data of the *last* `output` event. Every executor
  emits one, so with two unjoined leaf branches the result is whichever finished last.

---

## Conditional processing and routing

There are two mechanisms; both use the same [expression syntax](#expression-syntax):

- a step's **`condition` setting** decides whether that step processes an item (non-matching items pass through
  unchanged), and
- **conditional edges** decide which branch an item goes to.

### Step conditions

Every executor accepts a `condition` setting. It is evaluated for each input item **before** the executor runs:

- Single item: if the condition is false the item is passed on unchanged and the executor is skipped.
- List: matching items are processed, the rest are appended **after** the processed items unchanged (order
  changes). If no item matches, the list passes through.
- Skipped items get no `executor_logs` entry.

Combined with a parallel edge and `fan_in_aggregator` (see the multi-format example above), step conditions give
every branch every item and let each branch process only its own. Conditional edges are the more direct way to
route.

### Conditional edges

A conditional edge sends each item only to the targets whose condition matches it. List items are routed
individually; every target receives a list (possibly empty), so a join after the branches always completes and
each item comes out once. A target marked `default: true` receives the items that match none of the other
conditions. Conditional edges are Agent Framework conditional edges combined with per-item routing in the source
executor, so they work in the library, the API and the worker. This pipeline runs locally (verified with
`sample.pdf`, `sample.xlsx` and a CSV file):

```yaml
pipeline:
  name: route-by-file-type
  executors:
    - id: get_content
      type: content_retriever
    - id: extract_pdf
      type: pdf_extractor
    - id: extract_excel
      type: excel_extractor
    - id: unsupported
      type: pass_through
    - id: merge
      type: fan_in_aggregator
  edges:
    - from: get_content
      to:
        - target: extract_pdf
          condition: "id.filename regex_match '(?i)\\.pdf$'"
        - target: extract_excel
          condition: "id.filename regex_match '(?i)\\.xlsx$'"
        - target: unsupported
          default: true
    - from: [extract_pdf, extract_excel, unsupported]
      to: merge
      type: join
```

```mermaid
flowchart LR
    get_content -- ".pdf" --> extract_pdf
    get_content -- ".xlsx" --> extract_excel
    get_content -- "otherwise" --> unsupported
    extract_pdf & extract_excel & unsupported --> merge[fan_in_aggregator]
```

- A `condition` on a plain edge (`{from: a, to: b, condition: "..."}`) filters what `b` receives; the source's
  other, unconditional edges still receive every item.
- Conditional edges and step conditions combine: a branch can still skip individual items with its own
  `condition`.
- A branch can be a [sub-pipeline](#subpipeline), which keeps per-type chains readable (see
  [`samples/conditional_routing.yaml`](../contentflow-lib/samples/conditional_routing.yaml)).
- When the pipeline is started with a single `Content` instead of a list, an item that matches no condition is
  not sent anywhere; start pipelines with lists (the API and worker always do).

### Expression syntax

Conditions are parsed by [`SecureConditionEvaluator`](../contentflow-lib/contentflow/utils/secure_condition_evaluator.py)
(no `eval`). They are evaluated against `content.model_dump()`, so paths start with `id.`, `data.` or
`summary_data.`.

| Element | Syntax | Example |
|---|---|---|
| Field path | Dot notation, max depth 10; `[0]` or `['key']` indexing | `data.classification.category`, `data.pages[0].text` |
| Comparison | `==` `!=` `>` `>=` `<` `<=` | `data.classification.confidence >= 0.8` |
| Membership | `in` `not_in` (value is a list) | `data.doc_type in ['invoice', 'receipt']` |
| Text | `contains` `not_contains` `starts_with` `ends_with` `regex_match` | `id.filename regex_match '(?i)\.pdf$'` |
| Emptiness | `is_empty` `is_not_empty` (no value) | `data.summary is_not_empty` |
| Values | `'text'` or `"text"` (may contain spaces, `and`, `or`), integers, decimals, `true`/`false`, `[a, b]` lists; unquoted words are strings | `data.n == 5` (numeric) vs `data.n == '5'` (string) |
| Logic | `not`, `and`, `or` (case-insensitive), parentheses; `not in` / `not contains` are aliases of `not_in` / `not_contains` | `(data.kind == 'invoice' or data.kind == 'receipt') and not data.total is_empty` |

Behavior to design around (all verified):

- **Precedence:** `not` binds tighter than `and`, which binds tighter than `or`: `A or B and C` means
  `A or (B and C)`. Use parentheses to group.
- Operators and keywords are matched as **whole words**, so field names and values may contain them
  (`data.kind in ['pdf']`, `data.contains_pii == true`, `data.title == 'Terms and conditions'`).
- Missing fields evaluate as `None`: `==` is false, `!=` is true, and ordering or text comparisons (`>`,
  `contains`, `starts_with`, `regex_match`, …) are false. Test for presence with `is_empty`/`is_not_empty`.
- `ends_with`/`starts_with`/`contains` are case-sensitive; use `regex_match '(?i)…'` for case-insensitive tests.
- Step conditions are evaluated at run time (an invalid one fails the step according to `fail_pipeline_on_error`);
  edge conditions are checked when the pipeline is built. Expressions containing `;`, `eval(`, `exec(`,
  `__class__` and similar patterns are rejected.

Check an expression quickly with the library:

```python
from contentflow.utils import evaluate_condition

item = {"id": {"filename": "Q1.PDF"}, "data": {"classification": {"category": "invoice", "confidence": 0.91}}}
print(evaluate_condition("id.filename regex_match '(?i)\\.pdf$'", item))                    # True
print(evaluate_condition("data.classification.category in ['invoice', 'receipt'] and "
                         "not data.classification.confidence < 0.8", item))                 # True
```

---

## Per-item processing: `for_each_content` and sub-pipelines

### `for_each_content` (recommended)

`for_each_content` runs an inline chain of steps for each item, up to `max_concurrent` items in parallel, and
returns a flat list in input order. It is a single executor, so it works in the library, the API and the worker.

```yaml
pipeline:
  name: per-document-processing
  executors:
    - id: per_document
      type: for_each_content
      settings:
        max_concurrent: 2
        timeout_per_item_secs: 120
        continue_on_error: true
        steps:
          - id: get_content
            type: content_retriever
          - id: extract_pdf
            type: pdf_extractor
          - id: chunk
            type: recursive_text_chunker
            settings:
              input_field: pdf_output.text
  execution_sequence: [per_document]
```

| Setting | Default | Description |
|---|---|---|
| `steps` | required | List of `{id, type, settings}` definitions, same schema as top-level executors. Step ids appear as `<for_each_id>.<step_id>` in logs. |
| `max_concurrent` | 5 | Items processed in parallel (each item runs its steps sequentially). |
| `timeout_per_item_secs` | 300 | Timeout for one item through all steps. |
| `continue_on_error` | `true` | `true`: a failed item is returned unchanged with a `failed` log entry. `false`: the first failure fails the executor. |
| `preserve_order` | `true` | Results follow input order. |

Things to know:

- Steps honour their own settings: a step with `enabled: false` is skipped (and not created), and a step's
  `condition` is evaluated per item — non-matching items skip that step unchanged with a `skipped` log entry.
- Steps are created from the library's default catalog
  ([`contentflow-lib/executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml)), so custom executors used
  as steps must be registered there.
- A step that returns several items (for example `table_row_splitter`) expands the output list.
- Concurrency multiplies: `for_each_content.max_concurrent` × a step's own `max_concurrent`.

### `subpipeline`

`type: subpipeline` runs another pipeline as one step. Declare the sub-pipeline under the pipeline's
`subpipelines:` key — this form works in the library, the API and the worker:

```yaml
pipeline:
  name: batch_with_subpipeline
  subpipelines:
    - name: per_document
      executors:
        - id: extract_pdf
          type: pdf_extractor
        - id: chunk
          type: recursive_text_chunker
          settings:
            input_field: pdf_output.text
      execution_sequence: [extract_pdf, chunk]
  executors:
    - id: get_content
      type: content_retriever
    - id: process_document
      type: subpipeline
      settings:
        pipeline: per_document      # name of a sub-pipeline (or an inline definition)
        # max_iterations: 100       # superstep limit of the sub-pipeline
        # allow_direct_output: false
    - id: done
      type: pass_through
  execution_sequence: [get_content, process_document, done]
```

Behavior (verified):

- The sub-pipeline runs once per incoming batch, and only the outputs of its **final** executors are passed on:
  `done` above runs once. With several final executors (unjoined branches) their outputs are concatenated.
- The definition can also be another entry of a `pipelines:` document (library runs; the vault worker passes the
  whole document), or inline: `settings.pipeline: {executors: [...], execution_sequence: [...]}` (also usable as
  a `for_each_content` step). Sub-pipelines can call sub-pipelines; cycles fail the build.
- The API and worker pass the selected pipeline together with the other pipelines of a `pipelines:` document.
- **Saved pipelines.** The web UI's sub-pipeline node references a saved pipeline with `settings.pipeline_id`
  (plus its display name in `settings.pipeline`). `pipeline_id` is authoritative: the API and worker resolve it
  with the same governance as the pipeline itself (it must exist and be enabled; with approval required its
  approved revision runs), fill its `${execution.*}` with the parent run's values and reject `${inputs.*}` in it,
  nesting up to five levels without cycles. The API freezes the resolved revisions on the execution record so a
  recovered execution replays the same definitions. Library runs have no resolver, so a `pipeline_id` step fails
  the build — define the pipeline in the document instead. Hosts pass a resolver with
  `pipeline_resolver=` (it receives the step settings and returns a definition named `saved_<pipeline_id>`).
- `sub-pipeline` is accepted as an alias of the type; settings are validated against the catalog entry
  ([control-flow executors](executors/control-flow-and-pipelines.md#sub-pipeline-subpipeline)).
- Use `PipelineExecutor.from_pipeline_document(document, pipeline_name=None)` (or
  `from_pipeline_definition_dict` with a whole document) to run a pipeline whose sub-pipelines are siblings in a
  `pipelines:` list.

---

## Document sets

Document-set executors treat a group of related documents (quarterly reports, an application pack) as one unit.

```mermaid
flowchart LR
    I[document_set_initializer<br/>stamps set id, role, order] --> P[per-document steps<br/>for_each_content] --> C[document_set_collector<br/>one Content per set] --> A[cross_document_field_aggregator<br/>sum, avg, delta, trend] --> X[cross_document_comparison<br/>Azure OpenAI analysis]
```

This pipeline runs locally with the quarterly reports in `contentflow-lib/samples/99-assets/doc-set/`, where each
input item carries pre-parsed `revenue` and `net_income` values (verified):

```yaml
pipeline:
  name: quarterly-report-set
  executors:
    - id: init_set
      type: document_set_initializer
      settings:
        set_name: "FY2024 quarterly reports"
        ordering_strategy: filename_alpha
        role_mapping:
          "Q1": "Q1_2024"
          "Q2": "Q2_2024"
          "Q3": "Q3_2024"
          "Q4": "Q4_2024"
        validate_set_size: 4
    - id: collect_set
      type: document_set_collector
      settings:
        require_complete_set: true
        fields_to_collect: [revenue, net_income]
        output_key: document_set
    - id: aggregate
      type: cross_document_field_aggregator
      settings:
        aggregations:
          - field_path: data.revenue
            operations: [sum, avg, delta, pct_change, trend]
            output_key: revenue_analysis
          - field_path: data.net_income
            operations: [min, max, trend]
            output_key: net_income_analysis
  execution_sequence: [init_set, collect_set, aggregate]
```

- The initializer writes `document_set_id`, `document_set_name`, `document_set_role`, `document_set_order` and
  `document_set_total` into each item's `summary_data`. Ordering strategies: `filename_alpha`,
  `filename_numeric`, `explicit_mapping`, `last_modified`, `input_order`.
- The collector groups by set id and returns **one** `Content` for a single set (a list for several);
  `data.<output_key>` holds `set_id`, `set_name`, `total_documents` and the ordered `documents`.
- The aggregator writes `data.field_aggregations.aggregations.<output_key>` (operations `sum`, `avg`, `min`,
  `max`, `count`, `delta`, `pct_change`, `trend`, `values`).
- `cross_document_comparison` sends the consolidated set to Azure OpenAI with your `comparison_instructions`.

Each setting is documented in [Document-set executors](executors/document-sets.md); an end-to-end example is
in [Solution scenarios](15-solution-scenarios.md#8-document-set-comparison).

---

## Variables, secrets and placeholders

| Placeholder | Resolved by | When | Scope |
|---|---|---|---|
| `${ENV_VAR}` | Executor (`get_setting`) | When the executor reads the setting | Whole setting value only |
| `${keyvault:<name>}` / `${keyvault:<name>/<version>}` | Executor, from the Key Vault at `AZURE_KEY_VAULT_URL` | When the executor reads the setting | Whole setting value only |
| `${inputs.<name>}` | API execution runner | Before the pipeline is built | Anywhere in the definition (whole or embedded) |
| `${execution.id}`, `${execution.pipeline_id}` | API execution runner, vault worker, library (when still unfilled) | Before the pipeline is built | Anywhere in the definition (whole or embedded) |

### Environment variables and Key Vault references

- A setting is resolved only if its **entire** value is `${...}` and it is a top-level setting read through
  `get_setting()`. `"https://${HOST}/api"` stays literal, and references inside nested mappings or lists are not
  resolved.
- An unset environment variable logs a warning and the literal `${NAME}` is used (which then usually fails
  downstream).
- `${keyvault:<name>}` uses the workload identity (`AZURE_CLIENT_ID`) and requires `AZURE_KEY_VAULT_URL`
  (set by the deployment) and the *Key Vault Secrets User* role (granted to the workload identity by the
  deployment). Secret names are 1–127 characters `[0-9A-Za-z-]`, optional 32-hex version. Values are cached
  in memory for 5 minutes. A resolution failure raises; it never falls back to the literal reference.
- AI executors fall back to deployment configuration when `endpoint`/`deployment_name` are omitted:
  `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_DEPLOYMENT_NAME` (chat executors, `cross_document_comparison`) and
  `AZURE_CONTENT_UNDERSTANDING_ENDPOINT` (Content Understanding). `azure_openai_embeddings` has no fallback.

Environment variables set on the API and worker containers by the deployment (useful in pipelines):

| Variable | Value |
|---|---|
| `BLOB_STORAGE_ACCOUNT_NAME`, `BLOB_STORAGE_CONTAINER_NAME` | Workload storage account and its document container (`content`) |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT_NAME` | AI Services OpenAI endpoint and chat model deployment |
| `AZURE_CONTENT_UNDERSTANDING_ENDPOINT` | Content Understanding endpoint |
| `AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT` | Embedding model deployment (`text-embedding-3-large` by default), reusable by `azure_openai_embeddings` |
| `AZURE_KEY_VAULT_URL` | Workload Key Vault |

See the [configuration reference](12-configuration-reference.md) for the full list.

### Credential settings must be references

When a pipeline is saved through the API, settings whose names denote credentials must hold a `${...}` reference;
a literal value is rejected with `400` (*"Credential settings must reference a secret…"*). The check matches names
ending in `api_key`, `account_key`, `access_key`, `subscription_key`, `credential_key`, `cosmos_key`,
`primary_key`, `secondary_key`, `private_key`, `client_secret`, `secret`, `password`, `passwd`, `sas_token`, `sas`,
`token` or `connection_string` (for example `doc_intelligence_credential_key`, `ai_search_api_key`). Literal values
in stored documents are masked as `***REDACTED***` when returned. Prefer managed identity
(`*_credential_type: default_azure_credential`) and use keys only when a service does not support Entra ID.

```yaml
    - id: index
      type: ai_search_index_output
      settings:
        ai_search_account: "<search-service-name>"
        ai_search_index: "<index-name>"
        ai_search_credential_type: azure_key_credential      # only if Entra ID is not possible
        ai_search_api_key: "${keyvault:search-admin-key}"
        content_to_index_mappings: |
          {"id.unique_id": "id", "text": "content"}
```

### Execution parameters: `${inputs.<name>}` and `${execution.*}`

A pipeline declares a parameter simply by referencing `${inputs.<name>}` (name: letter or `_`, then up to 63
letters, digits or `_`). For each API execution:

- every referenced parameter must be supplied, and only referenced parameters are accepted (`400` otherwise);
- values must be strings (≤ 1024 characters, no `${`, no control characters), numbers or booleans;
- a whole-value placeholder keeps the type (`max_concurrent: "${inputs.parallelism}"` → `4`); an embedded
  placeholder is converted to text;
- `${execution.id}` and `${execution.pipeline_id}` scope outputs to the run.

```yaml
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "processed/${inputs.customer}/${execution.id}/"
        filename_template: "{id.unique_id}.json"
```

```http
POST /api/pipelines/<pipeline-id>/execute
Content-Type: application/json
Idempotency-Key: <unique-key>

{
  "inputs": {
    "content": [ { "id": { "container": "content", "path": "inbox/contract-001.pdf" } } ],
    "parameters": { "customer": "contoso" }
  }
}
```

Caller-supplied `content` items are restricted: `source_type` must be allowlisted (`azure_blob` by default), the
container must be in `EXECUTION_ALLOWED_CONTAINERS` (defaults to the document container), paths are normalised
and cannot traverse, and `data` keys that look like paths or URLs (`path`, `file`, `url`, `temp_file_path`, …)
are rejected. Request-level `configuration` overrides are not supported — declare parameters instead. Full
contract: [API reference](09-api-reference.md).

> [!NOTE]
> Only the API runner fills `${inputs.*}`; the vault worker fails a pipeline that references it with a clear error
> (see [Worker and vaults](10-worker-and-vaults.md)) and library runs leave it as is (substitute it yourself, see
> [testing](#testing-pipelines-locally)). `${execution.id}` and `${execution.pipeline_id}` are filled everywhere:
> by the API and the worker with their execution ids, and by the library with a new UUID per `execute()` call (or
> `PipelineExecutor.from_…(…, execution_id="…")`) and the pipeline name, so local runs write to the same kind of
> execution-scoped paths as hosted runs.

---

## Error handling, retries and timeouts

### Failure semantics (verified)

| `fail_pipeline_on_error` | `continue_on_error` | What happens when an item fails in a `ParallelExecutor`-based step |
|---|---|---|
| `true` (catalog default) | `true` (default) | The other items of the batch are still processed and the failed item gets a `failed` log entry; then the exception propagates and the run ends with status `failed` (`executor_failed` and `failed` events, then an `Error` event in `execute_stream`). |
| `true` | `false` | Items not yet started are skipped and the run fails. |
| `false` | `true` | The failed item keeps its data and gets a `failed` log entry; other items continue and later steps still run (and may fail on it too). The run completes; use `Content.get_status()` to find failed items. |
| `false` | `false` | Items not yet started are marked `failed` and skipped; the step's input passes through unchanged and the run continues. |

For executors that process the whole batch at once (`BaseExecutor`), an error fails the run when
`fail_pipeline_on_error` is `true`; otherwise the input passes through unchanged and each item gets a `failed` log
entry for that step.

Choose per step: keep `true` for steps whose failure makes the output meaningless (extraction, indexing of a
mandatory field); set `false` for best-effort enrichment so one bad document does not fail a batch.

### Retries

| Level | Mechanism |
|---|---|
| Executor | Built-in retry settings where the service call supports it: AI executors `max_retries`, `retry_backoff_seconds` (and `retry_backoff_factor` on `azure_openai_agent`); `ai_search_index_output` `max_retries`, `retry_delay`; Content Understanding `content_understanding_max_retries`, `content_understanding_retry_backoff_factor`. |
| API execution | An execution is re-run only if the replica that owns it disappears (lease expiry), up to `EXECUTION_MAX_ATTEMPTS` (3). A pipeline that fails is not retried. |
| Worker | A pipeline that fails is recorded as failed and its queue message is deleted (no retry). If task processing raises an unhandled exception, the message is redelivered after the visibility timeout until `MAX_TASK_RETRIES` deliveries, after which the vault execution is marked failed. See [Worker and vaults](10-worker-and-vaults.md). |

### Timeouts

| Setting | Scope |
|---|---|
| `timeout_secs` | Per item, inside a `ParallelExecutor`-based executor. |
| `timeout_per_item_secs` | Per item through all steps of `for_each_content`. |
| Service-specific (`content_understanding_timeout`, …) | One service call. |
| Pipeline `timeout` (API, default 600 s, max 86400) | Whole API execution; the execution fails with *"Execution timed out after N seconds"*. |

---

## Batching, concurrency and performance

| Knob | Where | Default | Guidance |
|---|---|---|---|
| `max_concurrent` per executor | Pipeline YAML | 3 (catalog) | Size against service quotas: Azure OpenAI TPM/RPM, Document Intelligence TPS, AI Search indexing throughput. |
| `for_each_content.max_concurrent` | Pipeline YAML | 5 | Multiplies with step concurrency. |
| Parallel branches | Pipeline YAML | — | Branches run concurrently; each branch's executors also apply `max_concurrent`. |
| `batch_size` on `azure_blob_input_discovery` | Pipeline YAML | 100 | In a vault, one queue task (and one execution record) per batch. Smaller batches give more parallelism across worker processes and smaller result documents. |
| `polling_interval_seconds` | Input executor settings | Not set (no catalog default) → worker uses `DEFAULT_POLLING_INTERVAL_SECONDS` (60 s in the deployment) | How often the vault re-crawls. |
| `EXECUTION_RUNNER_CONCURRENCY` | API setting | 4 | Concurrent executions per API replica. |
| `EXECUTION_MAX_CONTENT_ITEMS` | API setting | 100 | Max `inputs.content` items per request. |
| `NUM_PROCESSING_WORKERS` | Worker setting | 4 | Content worker processes per replica. |

Performance tips:

- Prefer `use_temp_file_for_content: true` (default) and avoid `include_content_bytes_as_field` and
  `include_full_result` for large files; they inflate every downstream message and stored result. Temp files go
  to the container's ephemeral storage (`/tmp/contentflow` by default) and are deleted when the run ends.
- Keep results small. API events are capped (`EXECUTION_EVENT_MAX_BYTES`, `EXECUTION_MAX_EVENTS`) and inline
  results above `EXECUTION_INLINE_RESULT_MAX_BYTES` (256 KB) are available only in the `result.json` artifact;
  vault outputs larger than a Cosmos DB item are replaced by a note. Use `field_selector` to drop bulky fields and
  write full payloads with `azure_blob_output`.
- Put cheap filters (`condition`, `field_selector`) before expensive AI calls.
- Chunk once, then embed or analyse chunks; see the chunk-level embedding pattern in
  [Solution scenarios](15-solution-scenarios.md#2-multi-format-extraction-chunking-and-embeddings).

---

## Testing pipelines locally

Set up the conda environment as described in [Local development](13-local-development.md) (`conda run -n
contentflow …`). Executors that call Azure use the library credential chain (Azure CLI → environment → managed
identity), so `az login` is enough for local runs against dev resources. The examples below use only local
executors and the files in `contentflow-lib/samples/99-assets`; they were run from the repository root.

### Run a pipeline file

Save the [`execution_sequence` example](#execution_sequence) as `local-pdf-chunking.yaml`, then:

```python
import asyncio
from pathlib import Path

from contentflow.models import Content, ContentIdentifier
from contentflow.pipeline import PipelineExecutor

ASSETS = Path("contentflow-lib/samples/99-assets")


def local_item(path: Path) -> Content:
    return Content(id=ContentIdentifier(
        canonical_id=path.name, unique_id=path.name, source_name="local",
        source_type="local_file", path=str(path), filename=path.name))


async def main():
    async with PipelineExecutor.from_config_file(
        config_path="local-pdf-chunking.yaml",
        pipeline_name="local-pdf-chunking",
        # executor_catalog_path="my_catalog.yaml",  # optional; defaults to contentflow-lib/executor_catalog.yaml
    ) as pipeline:
        result = await pipeline.execute([local_item(ASSETS / "sample.pdf")])

    print(result.status, f"{result.duration_seconds:.1f}s", result.error)
    for item in result.content:
        print(item.id.filename, item.get_status(), len(item.data["chunks"]), "chunks")
        print([(log.executor_id, log.status) for log in item.executor_logs])


asyncio.run(main())
```

`execute()` returns a `PipelineResult`: `pipeline_name`, `status` (`completed`/`failed`), `content` (data of the
last `output` event), `events`, `start_time`, `end_time`, `duration_seconds`, `error`, `metadata`.

### Run a definition dict and stream events

This is the code path the API runner and worker use. `from_pipeline_definition_dict()` also accepts a whole
parsed document (`{"pipeline": …}` / `{"pipelines": […]}`) and an optional `pipeline_name`.

```python
import asyncio
import yaml

from contentflow.models import Content, ContentIdentifier
from contentflow.pipeline import PipelineExecutor

definition = yaml.safe_load(open("local-pdf-chunking.yaml"))["pipeline"]
item = Content(id=ContentIdentifier(
    canonical_id="sample.pdf", unique_id="sample.pdf", source_name="local",
    source_type="local_file", path="contentflow-lib/samples/99-assets/sample.pdf", filename="sample.pdf"))


async def main():
    async with PipelineExecutor.from_pipeline_definition_dict(definition) as pipeline:
        async for event in pipeline.execute_stream([item]):
            if event.event_type in ("executor_invoked", "executor_completed", "executor_failed", "failed", "Error"):
                print(event.event_type, event.executor_id, event.error or "")


asyncio.run(main())
```

Event types you will see: `started`, `status`, `superstep_started`, `executor_invoked`, `output` (one per
executor), `executor_completed`, `superstep_completed`, and on failure `executor_failed`, `failed` plus a final
`Error` event.

### Validate before you save

```python
from contentflow.pipeline import PipelineFactory
import yaml

definition = yaml.safe_load(open("local-pdf-chunking.yaml"))["pipeline"]
factory = PipelineFactory.from_pipeline_definition_dict(definition)
print(factory.validate_pipeline_executors(definition["name"]))
# {'valid': True, 'errors': [], 'warnings': []}
```

`validate_pipeline_executors()` reports unknown types, missing required settings, type errors, invalid
conditions, invalid edges and undefined sub-pipelines as errors, and setting names that are not in the
executor's `settings_schema` as warnings. It does not create executors or call services.

### Simulate API parameters

The library fills `${execution.*}` itself; `${inputs.*}` parameters must be substituted before loading:

```python
import re

def fill_runtime_values(text: str, parameters: dict) -> str:
    """Rough local equivalent of the API runner's ${inputs.*} substitution."""
    return re.sub(r"\$\{inputs\.([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: str(parameters[m.group(1)]), text)
```

Apply it to the YAML text before `yaml.safe_load`. The API keeps the native type of whole-value parameters;
this helper always inserts text, which the catalog coerces for `integer`/`number`/`boolean` settings.

---

## Authoring in the web UI or in YAML

The [web UI](05-web-ui-guide.md) pipeline builder edits the same YAML: dropping executors and connecting them
produces a `pipeline:` document with `edges` (`sequential`, `parallel`, `join` with `wait_strategy: all`) and
UI-only `name`, `description` and `position` fields per executor. The settings dialog is generated from the
catalog `settings_schema` (`checkbox`, `select`, `number`, `textarea`, `input`; other `ui_component` values render
as text inputs). Templates in the UI are a good starting point.

Use the YAML editor (or files in source control) when you need reviewable diffs, comments, `for_each_content`
steps, or bulk changes. Both paths save through the same API, so the same validation, secret policy and
revision/approval rules apply.

---

## Governance: revisions, approval and execution

```mermaid
sequenceDiagram
    participant Author as Author (ContentFlow.Author)
    participant API as ContentFlow API
    participant Approver as Approver (ContentFlow.Approver)
    participant Operator as Operator (ContentFlow.Operator)
    participant Runner as Execution runner
    Author->>API: POST /api/pipelines (yaml)
    API->>API: Parse YAML, reject literal credentials
    API-->>Author: revision N, approval_status=draft
    Approver->>API: POST /api/pipelines/{id}/approve {revision: N}
    API->>API: Must be the current revision, approver must not be the author
    API-->>Approver: approved_revision=N (approved_yaml snapshot)
    Operator->>API: POST /api/pipelines/{id}/execute (inputs, Idempotency-Key)
    API-->>Operator: 202 Accepted, Location: /api/pipelines/executions/{execution_id}
    Runner->>Runner: Run approved snapshot, record events and outputs
    Runner->>Runner: Write content/executions/{execution_id}/result.json
```

- Every change to the YAML creates a new **revision** in `draft` state (changes to UI layout only do not); the
  previously approved revision stays executable until a new one is approved.
- Approval is for a specific, current revision. Separation of duties blocks self-approval unless
  `PIPELINE_ALLOW_SELF_APPROVAL=true`. With `PIPELINE_APPROVAL_REQUIRED=false`, executions use the current
  definition.
- Executions run the stored snapshot, so a later edit cannot change an accepted execution. Executions can be
  restricted to listed pipelines with `EXECUTION_ALLOWED_PIPELINES`.
- Saving and approving require `FEATURE_PIPELINE_AUTHORING_ENABLED`; deleting requires `ContentFlow.Admin`.
- Vault processing in the worker runs the approved revision when `PIPELINE_APPROVAL_REQUIRED` is true and skips
  disabled pipelines and pipelines without an approved revision ([Worker and vaults](10-worker-and-vaults.md)).

Roles, endpoints and audit events are described in [Security](04-security.md) and the
[API reference](09-api-reference.md).

---

## Best practices and anti-patterns

**Do**

- Use the `pipeline:` form, `snake_case` ids that describe the step (`extract_pdf`, not `step2`), and a
  `description`.
- Copy setting names from the catalog or the [executor reference](07-executor-reference.md); validate YAML before
  saving.
- Use managed identity everywhere; reference unavoidable keys as `${keyvault:<name>}`.
- Join parallel branches with `fan_in_aggregator`, give each branch its own output field, and end with one sink.
- Use `for_each_content` for multi-step per-document processing, conditional edges to route items, and
  `subpipelines:` to reuse chains of steps.
- Set `fail_pipeline_on_error` deliberately per step and check `Content.get_status()` in consumers.
- Scope outputs with `${execution.id}` or `{id.unique_id}` templates so reruns do not collide.
- Keep heavy payloads out of results: write them with `azure_blob_output`, then `field_selector` the rest.
- Test locally with representative files before submitting a revision for approval.

**Avoid**

| Anti-pattern | Why | Instead |
|---|---|---|
| Unjoined branches after conditional edges or fan-out | The result is whichever branch finished last | Join into `fan_in_aggregator` |
| `type: sequential` with a list in `to` | Build fails | Omit `type` or use `parallel` |
| `debug_mode` / settings outside `settings:` | Ignored | Put them under `settings:` |
| Joining into `pass_through` | Join target never runs | `fan_in_aggregator` |
| `pipeline_id` sub-pipeline references in library tests | No resolver outside the API/worker; the build fails | Define the sub-pipeline in the document (`subpipelines:`) for local runs |
| Literal keys in settings | Rejected by the API; leaks risk | Managed identity or `${keyvault:<name>}` |
| `${inputs.*}` in vault pipelines | The worker rejects the pipeline | Settings or environment variables |
| `web_scraper`/`content_retriever` as a vault's first input executor | Worker requires an `InputExecutor` | `azure_blob_input_discovery` first, or run via the API |
| Legacy formats (`workflows:`, `connectors:`, `custom_ai_prompt`, `batch_processor`, `document_intelligence_extractor`, …) | Not read / not registered | Current catalog types — see the [scenario catalogue](15-solution-scenarios.md) and the [samples](../contentflow-lib/samples/README.md) |
