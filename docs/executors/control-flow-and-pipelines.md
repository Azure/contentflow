# Control-flow and pipeline executors

These executors shape how items move through a pipeline rather than what happens to their content: a no-op placeholder, the join point for parallel branches, an inline per-item loop, and nested pipelines. Edges, conditions and parallel branches themselves are described in [Pipeline authoring](../06-pipeline-authoring.md).

Back to the [executor reference](../07-executor-reference.md)

**Contents**

- [Choosing a control-flow pattern](#choosing-a-control-flow-pattern)
- [Pass Through (`pass_through`)](#pass-through-pass_through)
- [Fan-In Aggregator (`fan_in_aggregator`)](#fan-in-aggregator-fan_in_aggregator)
- [For Each Content (`for_each_content`)](#for-each-content-for_each_content)
- [Sub-pipeline (`subpipeline`)](#sub-pipeline-subpipeline)

## Choosing a control-flow pattern

| Need | Use | Works in hosted runs (API and worker) |
|---|---|---|
| Skip a step for some items | `condition` on that step ([common settings](../07-executor-reference.md#common-settings)) | Yes |
| Send each item to one of several branches | Conditional edges (`to: [{target, condition}, {target, default: true}]`) ([Pipeline authoring](../06-pipeline-authoring.md#conditional-edges)) | Yes |
| Run independent steps concurrently on the same items, then continue | `edges` with `type: parallel` and `type: join` → `fan_in_aggregator` | Yes |
| Run a short chain of steps per item with bounded concurrency and per-item isolation of failures | `for_each_content` | Yes |
| Reuse a named chain of steps inside another pipeline | `subpipeline` | Yes — sub-pipeline under the pipeline's `subpipelines:` key or inline |
| A named no-op node (start, join target, placeholder) | `pass_through` | Yes |

## Pass Through (`pass_through`)

**Type:** `pass_through` · **Catalog category:** `Utility` · **Class:** `PassThroughExecutor` (BaseExecutor) · **Source:** [pass_through.py](../../contentflow-lib/contentflow/executors/pass_through.py)

Returns its input unchanged and appends a `completed` entry to each item's `executor_logs`.

**When to use:** as a placeholder while designing in the visual builder, as a single join target for conditional branches, as an explicit last step so the pipeline's final output comes from a predictable node, or to check what reaches a point in the pipeline with `debug_mode`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`).

_This executor has no executor-specific settings in the catalog._

**Example** (verified locally)

```yaml
pipeline:
  name: extract-and-finish
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
    - id: done
      type: pass_through
      settings:
        debug_mode: true
  execution_sequence: [retrieve, extract, done]
```

## Fan-In Aggregator (`fan_in_aggregator`)

**Type:** `fan_in_aggregator` · **Catalog category:** `transform` · **Class:** `FanInAggregator` (BaseExecutor) · **Source:** [fan_in_aggregator.py](../../contentflow-lib/contentflow/executors/fan_in_aggregator.py)

The join point after parallel branches. It accepts the lists produced by each incoming branch, flattens them, and merges items with the same `id.canonical_id` into one item.

**When to use:** always as the target of a `type: join` edge.

**Merge rules:** the first item seen for a `canonical_id` is kept; `data` and `summary_data` keys from later copies are added only if the key is not already present (first writer wins). `executor_logs` are not merged. The output is a list in first-seen order.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`).

_This executor has no executor-specific settings in the catalog._

**Example — two chunking strategies in parallel** (verified locally)

```yaml
pipeline:
  name: dual-chunking
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
    - id: small_chunks
      type: recursive_text_chunker
      settings:
        input_field: pdf_output.text
        output_field: small_chunks
        chunk_size: 500
        chunk_overlap: 50
    - id: large_chunks
      type: recursive_text_chunker
      settings:
        input_field: pdf_output.text
        output_field: large_chunks
        chunk_size: 2000
        chunk_overlap: 100
    - id: merge
      type: fan_in_aggregator
  edges:
    - from: retrieve
      to: extract
    - from: extract
      to: [small_chunks, large_chunks]
      type: parallel
    - from: [small_chunks, large_chunks]
      to: merge
      type: join
```

**Notes and gotchas**

- Within one process, parallel branches receive the **same `Content` objects**, so branches write into the same items concurrently. Give every branch its own `output_field`. Shared `summary_data` keys (both chunkers above write `chunks_created`) end up with whichever branch wrote last.
- `condition` is not evaluated by this executor's join handler. With `enabled: false` the join is connected directly to the next step when possible; otherwise the step stays as a pass-through.
- Branches fed by conditional edges always deliver a list (possibly empty), so the join completes even when no item took a branch.
- The `duplicate_field_merge_strategy` setting mentioned in the source docstring is not implemented.

## For Each Content (`for_each_content`)

**Type:** `for_each_content` · **Catalog category:** `control_flow` · **Class:** `ForEachContentExecutor` (BaseExecutor) · **Source:** [for_each_content.py](../../contentflow-lib/contentflow/executors/for_each_content.py)

Runs an inline list of executor steps over each item, items in parallel (up to `max_concurrent`) and steps in sequence, with a per-item timeout. Outputs keep the input order; steps that return several items (for example `table_row_splitter`) are flattened into the result.

**When to use:** per-document chains inside a larger pipeline — for example process each document of a [document set](document-sets.md) before collecting the set — and as the hosted-run alternative to `subpipeline`.

**Reads / writes:** whatever the inner steps read and write. Each inner step is created from the default catalog with the id `<for-each id>.<step id>` and adds its own `executor_logs` entries; the for-each executor adds one `completed` (or `failed`) entry per item.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`false`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`5`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `steps` | array | — | **yes** | Ordered list of executor step definitions. Each step is a dict with 'id' (str), 'type' (str referencing an executor catalog ID), and optional 'settings' (dict). Items flow through steps sequentially. |
| `timeout_per_item_secs` | integer | `300` | no | Timeout for processing a single item through all steps. Minimum: 1. |
| `preserve_order` | boolean | `true` | no | Return results in the same order as the input list |

**Example — process each document of a set, then collect** (structure verified locally with `pdf_extractor` and `recursive_text_chunker` steps)

```yaml
pipeline:
  name: per-document-processing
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
        ordering_strategy: filename_alpha
    - id: each_document
      type: for_each_content
      settings:
        max_concurrent: 4
        timeout_per_item_secs: 600
        continue_on_error: true
        steps:
          - id: extract
            type: pdf_extractor
          - id: chunk
            type: recursive_text_chunker
            settings:
              input_field: pdf_output.text
              separators: ["\n\n", "\n", ". ", " "]
          - id: summarize
            type: text_summarizer
            settings:
              input_field: pdf_output.text
              summary_length: short
    - id: collect
      type: document_set_collector
      settings:
        fields_to_collect: ["summary"]
  execution_sequence: [retrieve, init_set, each_document, collect]
```

**Notes and gotchas**

- Inner steps honour their own settings: a step with `enabled: false` is skipped (and not created, so it may lack required settings), and a step's `condition` is evaluated per item — non-matching items skip that step unchanged and get a `skipped` log entry (`<for_each_id>.<step_id>`).
- **Failure handling.** A failing step fails that item. With `continue_on_error: true` (default) the original item is passed through with a `failed` log entry. With `continue_on_error: false` the error propagates, but because this executor's catalog default is `fail_pipeline_on_error: false`, the run still completes and the batch moves on as it was when the error occurred (items are modified in place, so earlier steps' results remain; verified). To make one bad item fail the run, set both `continue_on_error: false` and `fail_pipeline_on_error: true`.
- `timeout_per_item_secs` covers all steps for one item; inner `ParallelExecutor` steps also apply their own `timeout_secs`.
- Steps are resolved from the library's default `executor_catalog.yaml`, not from a custom catalog passed to the pipeline factory.
- `preserve_order` is accepted, but order is always preserved.

## Sub-pipeline (`subpipeline`)

**Type:** `subpipeline` · **Catalog category:** `pipeline` · **Class:** `SubPipelineExecutor` (BaseExecutor) · **Source:** [subpipeline_executor.py](../../contentflow-lib/contentflow/executors/subpipeline_executor.py)

Runs another pipeline as a single step. The nested pipeline is built from a definition in the same YAML document — under the current pipeline's `subpipelines:` key (works in every host), in the document's `pipelines:` list, or inline under `settings.pipeline` — and runs once per incoming batch. Only the outputs of the nested pipeline's **final** executors are passed on, so the next step runs once per batch.

**When to use:** to reuse or encapsulate a named chain of steps (for example one extraction chain shared by several branches, or a type-specific branch behind a [conditional edge](../06-pipeline-authoring.md#conditional-edges)). For per-item chains with bounded concurrency and per-item failure isolation, [`for_each_content`](#for-each-content-for_each_content) is usually simpler.

**Reads / Writes:** whatever the nested pipeline reads and writes; the step adds no fields of its own.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `pipeline` | string | — | no | Name of the nested pipeline (defined under 'subpipelines' of this pipeline or in the document's 'pipelines' list), or an inline pipeline definition (mapping with executors and execution_sequence or edges) |
| `pipeline_id` | string | — | no | ID of a saved pipeline; resolved by the API/worker under the same approval rules. Takes precedence over 'pipeline', which is then only a display name. Library runs need the pipeline defined in the document instead. |
| `max_iterations` | integer | `100` | no | Maximum supersteps of the nested pipeline. Minimum: 1. |
| `allow_direct_output` | boolean | `false` | no | Emit the nested pipeline's result as pipeline output only, without sending it to the next executor |

**Example — sub-pipeline declared under `subpipelines:`** (runs in the library, through the API and in a vault; verified locally)

```yaml
pipeline:
  name: main
  subpipelines:
    - name: extract_and_chunk
      executors:
        - id: extract
          type: pdf_extractor
        - id: chunk
          type: recursive_text_chunker
          settings:
            input_field: pdf_output.text
      execution_sequence: [extract, chunk]
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
    - id: per_document
      type: subpipeline
      settings:
        pipeline: extract_and_chunk
    - id: done
      type: pass_through
  execution_sequence: [retrieve, per_document, done]
```

**Notes and gotchas**

- **Where the definition can live.** `subpipelines:` inside the `pipeline:` definition, the other pipelines of a `pipelines:` document (the API and worker pass the selected pipeline together with its siblings), or inline (`pipeline: {executors: [...], execution_sequence: [...]}`, also usable as a `for_each_content` step).
- **Saved pipelines (`pipeline_id`).** The web UI's sub-pipeline node references another saved pipeline with `pipeline_id` (and writes its display name to `pipeline`). `pipeline_id` takes precedence: the API and worker resolve it under the same rules as the pipeline itself — it must exist and be enabled and, when approval is required, its approved revision is used — and fill its `${execution.*}` placeholders with the parent run's values; a referenced pipeline may not use `${inputs.*}`, nesting is limited to five levels and cycles are rejected. The API freezes the resolved revisions on the execution record (see [API reference](../09-api-reference.md)). Library runs have no resolver, so a `pipeline_id` step fails the build (*pipeline_id references are resolved by the API/worker; define the pipeline in the document for library runs*).
- `type: sub-pipeline` is accepted as an alias of `subpipeline`. Sub-pipeline cycles (a pipeline that reaches itself) fail the build.
- With several final executors in the nested pipeline (unjoined branches), their outputs are concatenated into one list.
- `allow_direct_output: true` makes the nested result a pipeline output only (nothing is sent to the next step).
- Executors inside the sub-pipeline keep their own error handling; if the nested run fails, this step fails according to its `fail_pipeline_on_error`.
