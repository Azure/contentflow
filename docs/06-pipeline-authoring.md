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
| YAML forms | `pipeline:` or `pipelines:` (file); one definition dict | `pipeline:`, `pipelines:` (matched by pipeline name, or the only entry) or a bare definition | `pipeline:` or a bare definition (not a `pipelines:` list) |
| Definition used | The file you load | The **approved** revision (when `PIPELINE_APPROVAL_REQUIRED=true`, the default) | The pipeline's **current** `yaml` |
| Workflow input | Whatever you pass to `execute()` | `inputs.content` (list; `azure_blob` items in allowlisted containers only) | A batch of items discovered by the input executor |
| Input executors | Run like any other step | Run like any other step (for example `azure_blob_input_discovery` lists blobs itself) | The first `input`-category executor runs as a crawler; it is removed before the batch is processed |
| `${inputs.*}`, `${execution.*}` | Not substituted | Substituted | Not substituted |
| `subpipeline` | Supported (multi-pipeline file) | Not supported | Not supported |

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
# Form 2: several pipelines in one document. Needed only for library sub-pipelines.
pipelines:
  - name: per-document
    executors: [...]
    execution_sequence: [...]
  - name: main
    executors: [...]
    execution_sequence: [...]
```

The library's `PipelineFactory.from_config_file()` reads `pipelines:` and/or `pipeline:` (both may be present). The
API stores the YAML exactly as authored and, at execution time, picks the definition whose `name` matches the
pipeline's name (or the only entry). Prefer Form 1 for anything you deploy.

### Pipeline fields

| Field | Type | Required | Description |
|---|---|---|---|
| `name` | string | Yes | Pipeline name. The library looks pipelines up by this name. |
| `description` | string | No | Free text (shown in the UI). |
| `executors` | list | Yes | Executor instances (non-empty; the API rejects a definition without executors). |
| `execution_sequence` | list of ids | One of these | Linear order. Each id is connected to the next. |
| `edges` | list | One of these | Graph edges (sequential, parallel fan-out, join fan-in). **If `edges` is present it is used and `execution_sequence` is ignored** (except as a fallback to find the start executor). |

Unknown pipeline-level keys are ignored. The legacy keys used by some older samples (`workflows:`,
`subworkflows:`, `connectors:`, `workflow.steps`) are **not** read by the current engine.

### Executor fields

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | Yes | Instance id, unique within the pipeline. Appears in events, logs and `executor_logs`. A duplicate id silently replaces the earlier definition. |
| `type` | string | Yes | Catalog `id` (for example `pdf_extractor`) or `subpipeline`. Unknown types fail pipeline creation: `Executor '<id>': type '<type>' not found in registry`. |
| `settings` | mapping | No | Instance settings, validated against the catalog `settings_schema`. |
| `name`, `description`, `position` | — | No | Written by the web UI for display; ignored by the engine. |

Any other key at executor level is ignored. In particular `debug_mode: true` next to `type` (as in several older
samples) has no effect; it must be inside `settings`.

### Settings common to all executors

| Setting | Type | Catalog default | Behavior |
|---|---|---|---|
| `enabled` | boolean | `true` | `false` removes the executor **at build time**, together with every edge to or from it. See the warning below. |
| `condition` | string | `null` | Per-item filter; non-matching items pass through unchanged. See [conditional processing](#conditional-processing-and-routing). |
| `fail_pipeline_on_error` | boolean | `true` for almost every executor (`false` for `for_each_content` and `cosmos_db_lookup`) | `true`: an exception fails the whole run. `false`: the input passes through and failures are recorded on the items. |
| `debug_mode` | boolean | `false` | Verbose `DEBUG` logging for the executor. |

Executors built on `ParallelExecutor` (most extractors, AI executors, chunker, retrievers, outputs) add:

| Setting | Type | Catalog default | Behavior |
|---|---|---|---|
| `max_concurrent` | integer | 3 (varies by executor) | Items processed concurrently inside this executor. `1` processes sequentially. |
| `timeout_secs` | integer/number | 300 (varies) | Timeout per item. A timeout is handled like any other item error. |
| `continue_on_error` | boolean | `true` | Present in the schema but **not used** by `ParallelExecutor`; per-item failure handling is controlled by `fail_pipeline_on_error`. It is honoured only by `for_each_content`. |

> [!WARNING]
> `enabled: false` does not turn a step into a pass-through. The factory skips the executor and every edge that
> references it, so in `execution_sequence: [a, b, c]` disabling `b` leaves `c` unreachable and the run ends after
> `a` (verified). To bypass a step temporarily, rewire the sequence/edges or give it a `condition` that never
> matches.

### How settings are validated

When an executor is created from the catalog, `ExecutorConfig.validate_settings()`:

1. Raises if a setting marked `required: true` is missing — **even if the catalog also defines a default**
   (for example `doc_intelligence_endpoint`, or `input_field`/`output_field` on `azure_openai_embeddings`).
2. Applies catalog defaults for settings you omit (this is why `fail_pipeline_on_error` is `true` by default).
3. Coerces types: `integer`/`number` from strings, `boolean` from `"true"/"1"/"yes"`, and **anything** to `str`
   for `string` settings. A YAML list given to a `string` setting becomes its Python text (`"['a', 'b']"`), so
   follow the catalog type: use comma-separated strings for settings such as `file_extensions`,
   `entity_types`, `pii_types` and `start_urls`, and JSON text for `mappings`, `selectors` or
   `content_to_index_mappings`. Settings typed `array`/`object` (for example `categories`, `steps`,
   `aggregations`, `fields_to_collect`, `role_mapping`) take native YAML lists and mappings.
4. Checks `min`/`max`; checks `options` only for required settings.
5. Passes **unknown settings through** without error — a misspelt key is silently ignored. Validate YAML before
   you save it (see [testing](#testing-pipelines-locally)).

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

Rules verified against `PipelineFactory`:

- The start executor is the one that appears as a `from` but never as a `to`. Exactly one entry point is
  supported; with several candidates the choice is arbitrary.
- A list-valued `to` **must** use `type: parallel` and a list-valued `from` **must** use `type: join`; otherwise
  pipeline creation fails with `TypeError: unhashable type: 'list'`.
- `wait_strategy` and `description` on edges are accepted (the UI writes `wait_strategy: all`) but are
  informational; a join always waits for all sources.
- An unknown `type` is treated as `sequential`. There is **no conditional edge type**: the form
  `to: [{target: x, condition: "..."}]` used by some older samples fails at build time. Route with
  [`condition` settings](#conditional-processing-and-routing) instead.
- Edges that reference an unknown or disabled executor are skipped with a warning.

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

Every executor accepts a `condition` setting. It is evaluated for each input item **before** the executor runs:

- Single item: if the condition is false the item is passed on unchanged and the executor is skipped.
- List: matching items are processed, the rest are appended **after** the processed items unchanged (order
  changes). If no item matches, the list passes through.
- Skipped items get no `executor_logs` entry.

Combined with a parallel edge and `fan_in_aggregator`, this is how ContentFlow routes items to different branches
(see the multi-format example above, and the [routing scenario](15-solution-scenarios.md#10-conditional-routing)).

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
| Values | `'text'` or `"text"`, integers, decimals, `true`/`false`, `[a, b]` lists; unquoted words are strings | `data.n == 5` (numeric) vs `data.n == '5'` (string) |
| Logic | `and`, `or` (case-insensitive) | `summary_data.language == 'en' and data.score > 2` |

Behavior and limitations to design around (all verified):

- **Precedence:** the expression is split on `and` first, then each part on `or`, so `A or B and C` means
  `(A or B) and C`. Parentheses only strip a pair around a single comparison; they cannot group.
- **Operator keywords are matched as substrings, longest first.** If a field name or value contains an operator
  word, the split happens in the wrong place: `data.kind in ['pdf']` fails because `kind` contains `in`, and
  `data.contains_pii == true` fails because of `contains`. Rename the field (for example with `field_mapper`) or
  rewrite the test (`data.kind == 'pdf' or data.kind == 'docx'`).
- Quoted values must not contain the words ` and ` or ` or `.
- Missing fields evaluate as `None`: `!=` is true, comparisons such as `>` raise. Test for presence with
  `is_empty`/`is_not_empty`; `== null` is rejected.
- `ends_with`/`starts_with`/`contains` are case-sensitive; use `regex_match '(?i)…'` for case-insensitive tests.
- An invalid expression raises at run time; the executor then fails according to `fail_pipeline_on_error`.
  Expressions containing `;`, `eval(`, `exec(`, `__class__` and similar patterns are rejected.

Check an expression quickly with the library:

```python
from contentflow.utils import evaluate_condition

item = {"id": {"filename": "Q1.PDF"}, "data": {"classification": {"category": "invoice", "confidence": 0.91}}}
print(evaluate_condition("id.filename regex_match '(?i)\\.pdf$'", item))                    # True
print(evaluate_condition("data.classification.category == 'invoice' and "
                         "data.classification.confidence >= 0.8", item))                    # True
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

- Steps are called directly (`process_input`), so a step's own `condition` and `enabled` settings are **not**
  evaluated. Put conditions on the `for_each_content` executor itself.
- Steps are created from the library's default catalog
  ([`contentflow-lib/executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml)), so custom executors used
  as steps must be registered there.
- A step that returns several items (for example `table_row_splitter`) expands the output list.
- Concurrency multiplies: `for_each_content.max_concurrent` × a step's own `max_concurrent`.

### `subpipeline` (library only)

`type: subpipeline` embeds another pipeline from the **same `pipelines:` document**:

```yaml
pipelines:
  - name: per_document
    executors:
      - id: extract_pdf
        type: pdf_extractor
      - id: chunk
        type: recursive_text_chunker
        settings:
          input_field: pdf_output.text
    execution_sequence: [extract_pdf, chunk]

  - name: batch_with_subpipeline
    executors:
      - id: get_content
        type: content_retriever
      - id: process_document
        type: subpipeline
        settings:
          pipeline: per_document      # name of the pipeline above
          # max_iterations: 100       # superstep limit of the sub-pipeline
          # allow_direct_output: false
      - id: done
        type: pass_through
    execution_sequence: [get_content, process_document, done]
```

Limitations (verified):

- The API runner and the worker build a single pipeline definition, so `subpipeline` fails there with
  `Subworkflow '<name>' not found in pipelines configuration`. Use `for_each_content` for deployed pipelines.
- The sub-pipeline is wrapped in an Agent Framework `WorkflowExecutor` that forwards **every** inner executor
  output downstream. The executor after a sub-pipeline therefore runs once per inner step (three times for a
  three-step sub-pipeline). Make the sub-pipeline the last step, or use `for_each_content`.
- The type is `subpipeline`; `sub-pipeline` (used by samples 19 and 21) is not registered.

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
| `${execution.id}`, `${execution.pipeline_id}` | API execution runner | Before the pipeline is built | Anywhere in the definition (whole or embedded) |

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
> Only the API runner fills `${inputs.*}` and `${execution.*}`. The vault worker and the library do not, so the
> literal text remains (and `${execution.id}` inside a blob `path_template` then renders as `$unknown`). Avoid these
> placeholders in vault pipelines; for local tests, substitute them yourself (see
> [testing](#testing-pipelines-locally)).

---

## Error handling, retries and timeouts

### Failure semantics (verified)

| `fail_pipeline_on_error` | What happens when an item fails |
|---|---|
| `true` (catalog default) | The exception propagates; the run ends with status `failed` (`executor_failed` and `failed` events, then an `Error` event in `execute_stream`). |
| `false` | `ParallelExecutor`-based executors record a `failed` log entry with the error on that item and return it unchanged; other items continue and later steps still run (and may fail on it too). The run completes; use `Content.get_status()` to find failed items. For other executors the whole input passes through unchanged. |

Choose per step: keep `true` for steps whose failure makes the output meaningless (extraction, indexing of a
mandatory field); set `false` for best-effort enrichment so one bad document does not fail a batch.

### Retries

| Level | Mechanism |
|---|---|
| Executor | Built-in retry settings where the service call supports it: AI executors `max_retries`, `retry_backoff_seconds` (and `retry_backoff_factor` on `azure_openai_agent`); `ai_search_index_output` `max_retries`, `retry_delay`; Content Understanding `content_understanding_max_retries`, `content_understanding_retry_backoff_factor`. |
| API execution | An execution is re-run only if the replica that owns it disappears (lease expiry), up to `EXECUTION_MAX_ATTEMPTS` (3). A pipeline that fails is not retried. The pipeline-level `retries` and `retry_delay` fields are stored but not used by the runner. |
| Worker | A pipeline that fails is recorded as failed and its queue message is deleted (no retry). If task processing raises an unhandled exception, the message is not deleted and is redelivered after `QUEUE_VISIBILITY_TIMEOUT_SECONDS`. Note that the `MAX_TASK_RETRIES` check compares a `retry_count` that the current worker never increments. See [Worker and vaults](10-worker-and-vaults.md). |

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
| `polling_interval_seconds` | Input executor settings | Not set → worker uses `DEFAULT_POLLING_INTERVAL_SECONDS` (60 s in the deployment) | How often the vault re-crawls. The worker reads the raw setting, so the catalog default (300) does not apply. |
| `EXECUTION_RUNNER_CONCURRENCY` | API setting | 4 | Concurrent executions per API replica. |
| `EXECUTION_MAX_CONTENT_ITEMS` | API setting | 100 | Max `inputs.content` items per request. |
| `NUM_PROCESSING_WORKERS` | Worker setting | 4 | Content worker processes per replica. |

Performance tips:

- Prefer `use_temp_file_for_content: true` (default) and avoid `include_content_bytes_as_field` and
  `include_full_result` for large files; they inflate every downstream message and stored result. Temp files go
  to the container's ephemeral storage (`./tmp/contentflow`).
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

This is the code path the API runner and worker use.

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

`validate_pipeline_executors()` reports unknown types, missing required settings and type errors, but not
misspelt setting names, edges, or condition syntax. Also check that every settings key exists in the executor's
`settings_schema`, that list-valued edges carry `type: parallel`/`join`, and that conditions parse
(`SecureConditionEvaluator().validate_condition_string(...)`).

### Simulate API placeholders

```python
import re

def fill_runtime_values(text: str, parameters: dict, execution_id: str = "local-test") -> str:
    """Rough local equivalent of the API runner's ${inputs.*} / ${execution.*} substitution."""
    text = re.sub(r"\$\{inputs\.([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: str(parameters[m.group(1)]), text)
    return text.replace("${execution.id}", execution_id).replace("${execution.pipeline_id}", "local")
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
- Vault processing in the worker reads the pipeline's current `yaml`, not the approved snapshot. Treat
  attaching a pipeline to an enabled vault as a release step and control who holds the Author role.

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
- Use `for_each_content` for multi-step per-document processing in deployed pipelines.
- Set `fail_pipeline_on_error` deliberately per step and check `Content.get_status()` in consumers.
- Scope outputs with `${execution.id}` (API runs) or `{id.unique_id}` templates so reruns do not collide.
- Keep heavy payloads out of results: write them with `azure_blob_output`, then `field_selector` the rest.
- Test locally with representative files before submitting a revision for approval.

**Avoid**

| Anti-pattern | Why | Instead |
|---|---|---|
| Conditional edges (`to: [{target, condition}]`) | Not implemented; build fails | `condition` settings + parallel edge + `fan_in_aggregator` |
| `to: [a, b]` without `type: parallel` | Build fails | Add `type: parallel` (or `join` for list `from`) |
| `enabled: false` on a middle step | Truncates the graph | Rewire or use a never-true `condition` |
| `debug_mode` / settings outside `settings:` | Ignored | Put them under `settings:` |
| YAML lists for `string` settings (`file_extensions: [".pdf"]`) | Coerced to `"['.pdf']"` | `file_extensions: ".pdf,.docx"` |
| Joining into `pass_through` | Join target never runs | `fan_in_aggregator` |
| `subpipeline` in API/vault pipelines | Not supported there | `for_each_content` |
| Literal keys in settings | Rejected by the API; leaks risk | Managed identity or `${keyvault:<name>}` |
| `${inputs.*}` in vault pipelines | Never substituted | Settings or environment variables |
| `web_scraper`/`content_retriever` as a vault's first input executor | Worker requires an `InputExecutor` | `azure_blob_input_discovery` first, or run via the API |
| Legacy sample formats (`workflows:`, `connectors:`, `custom_ai_prompt`, `batch_processor`, `document_intelligence_extractor`, …) | Not read / not registered | Current catalog types — see the [scenario catalogue](15-solution-scenarios.md) |
