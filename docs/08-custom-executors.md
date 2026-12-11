# Building custom executors

This guide shows how to extend ContentFlow with your own executors: choosing a base class, implementing the
processing method, handling settings, credentials and logging, registering the executor in the catalog,
deploying it, and testing it. The code samples on this page were run against the library in this repository.

**Contents**

- [When to build a custom executor](#when-to-build-a-custom-executor)
- [How executors run](#how-executors-run)
- [Choosing a base class](#choosing-a-base-class)
- [Implementing a ParallelExecutor](#implementing-a-parallelexecutor)
- [Implementing a BaseExecutor](#implementing-a-baseexecutor)
- [Implementing an InputExecutor](#implementing-an-inputexecutor)
- [Building on the Azure OpenAI agent executor](#building-on-the-azure-openai-agent-executor)
- [Settings](#settings)
- [Credentials and secrets](#credentials-and-secrets)
- [Logging and redaction](#logging-and-redaction)
- [Writing results](#writing-results)
- [Registering in `executor_catalog.yaml`](#registering-in-executor_catalogyaml)
- [Packaging and deployment](#packaging-and-deployment)
- [Testing](#testing)
- [Checklist](#checklist)

---

## When to build a custom executor

Check whether configuration is enough first:

| Need | Without code |
|---|---|
| A new LLM task (extract X, classify by Y, rewrite Z) | `azure_openai_agent` with `instructions` and `parse_response_as_json: true` |
| Rename, copy or reshape fields | `field_mapper`, `field_selector` |
| Different processing per document type | Conditional edges or `condition` settings ([routing](06-pipeline-authoring.md#conditional-processing-and-routing)) |
| Reuse a chain of steps | `subpipeline` with `subpipelines:` ([sub-pipelines](06-pipeline-authoring.md#subpipeline)) |
| Per-document multi-step chains | `for_each_content` |
| Enrich from a reference database | `cosmos_db_lookup` |

Build a custom executor when you need a new connector (a source or sink that ContentFlow does not support), a
deterministic algorithm (validation, scoring, business rules), a specialised AI task you want to package with a
fixed prompt and schema, or a new crawler for vaults.

---

## How executors run

```mermaid
classDiagram
    class Executor {
        <<Agent Framework>>
    }
    class BaseExecutor {
        +settings
        +enabled, condition, fail_pipeline_on_error, debug_mode
        +get_setting(key, default, required, strip, unescape)
        +get_list_setting(key) / get_json_setting(key)
        +cleanup()
        +handle_content(input, ctx) handler
        +process_input(input, ctx)*
    }
    class ParallelExecutor {
        +max_concurrent, timeout_secs
        +process_input(input, ctx)
        +process_content_item(content)*
    }
    class InputExecutor {
        +polling_interval_seconds, max_results, batch_size
        +crawl(checkpoint_timestamp)*
        +process_input(input, ctx)*
    }
    Executor <|-- BaseExecutor
    BaseExecutor <|-- ParallelExecutor
    BaseExecutor <|-- InputExecutor
    ParallelExecutor <|-- AzureOpenAIAgentExecutor
```

Abstract methods (shown in italics) are the ones you implement.

1. **Instantiation.** `ExecutorRegistry.create_executor_instance()` validates the instance settings against the
   catalog `settings_schema` (required check, defaults, type coercion), imports `module_path`, checks that
   `class_name` is a `BaseExecutor` subclass, and calls `cls(id=<instance id>, settings=<validated settings>)`.
   A new instance is created every time a pipeline is built (each API execution and each worker task).
2. **Invocation.** The Agent Framework calls `BaseExecutor.handle_content()` (decorated with `@handler`). You
   normally do not implement a handler. It:
   - evaluates `condition` per item and passes non-matching items through;
   - calls your `process_input()` (which `ParallelExecutor` implements for you);
   - checks that the result is a `Content` or a list of `Content` (otherwise `TypeError`);
   - sends the result to the next executors (per item, when the pipeline gives the executor conditional edges)
     and emits an `output` event;
   - on an exception, re-raises if `fail_pipeline_on_error` is true (the default), otherwise adds a `failed` log
     entry to each input item and passes the original input on.
4. **Clean-up.** When a run ends, `PipelineExecutor` calls `await executor.cleanup()` on every executor. Override it
   to release what the run created (the retrievers delete their temporary files there).
3. **Concurrency.** `ParallelExecutor` calls `process_content_item()` concurrently (up to `max_concurrent`) on the
   **same instance**. Keep per-item state in local variables, not on `self`.

---

## Choosing a base class

```mermaid
flowchart TD
    Q1{"Discovers content from an external<br/>source on a schedule (vault)?"} -->|Yes| IE["InputExecutor<br/>implement crawl + process_input"]
    Q1 -->|No| Q2{Processes each item<br/>independently?}
    Q2 -->|Yes| Q3{LLM task with a fixed prompt?}
    Q3 -->|Yes| AI[AzureOpenAIAgentExecutor subclass]
    Q3 -->|No| PE[ParallelExecutor<br/>implement process_content_item]
    Q2 -->|No: needs the whole batch,<br/>splits or merges items| BE[BaseExecutor<br/>implement process_input]
```

| Base class | Implement | You get for free | Typical use |
|---|---|---|---|
| `ParallelExecutor` (`contentflow.executors.parallel_executor`) | `process_content_item(content)` | Concurrency (`max_concurrent`), per-item timeout (`timeout_secs`), a `completed`/`failed` `ExecutorLogEntry` per item, per-item failure isolation (`continue_on_error`, `fail_pipeline_on_error`) | API calls, extraction, enrichment |
| `BaseExecutor` (`contentflow.executors.base`) | `process_input(input, ctx)` | Settings, conditions, error policy | Batch-level logic, splitting one item into many, aggregation |
| `InputExecutor` (`contentflow.executors.input_executor`) | `crawl(checkpoint_timestamp)` and `process_input(input, ctx)` | `polling_interval_seconds`, `max_results`, `batch_size` | Vault content discovery |
| `AzureOpenAIAgentExecutor` (`contentflow.executors.azure_openai_agent_executor`) | `__init__` that sets `instructions`; optional post-processing | Endpoint/deployment resolution, retries with backoff, JSON parsing, unsupported-option handling | Packaged LLM tasks |

---

## Implementing a ParallelExecutor

A rule-based tagger: it adds labels to each item when keywords occur in a text field. Place it in
`contentflow-lib/contentflow/executors/keyword_tagger.py`.

```python
"""Tag content items with business labels based on keyword rules."""

import logging
import re
from typing import Any, Dict, List, Optional

from contentflow.executors.parallel_executor import ParallelExecutor
from contentflow.models import Content

logger = logging.getLogger("contentflow.executors.keyword_tagger")


class KeywordTaggerExecutor(ParallelExecutor):
    """
    Tag each content item with labels whose keywords occur in a text field.

    Configuration (settings dict):
        - input_field (str): Dot path of the text to scan. Default: "text"
        - output_field (str): Field that receives the list of labels. Default: "tags"
        - rules (str | dict): JSON object (or dict) of label -> list of keywords. Required.
        - case_sensitive (bool): Match keywords case-sensitively. Default: False
        Also the ParallelExecutor and BaseExecutor settings apply.
    """

    def __init__(self, id: str, settings: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(id=id, settings=settings, **kwargs)
        self.input_field = self.get_setting("input_field", default="text")
        self.output_field = self.get_setting("output_field", default="tags")
        self.case_sensitive = self.get_setting("case_sensitive", default=False)

        # A YAML mapping or JSON text (what the web UI's textarea stores)
        rules = self.get_json_setting("rules", required=True)
        if not rules:
            raise ValueError(f"{self.id}: 'rules' must be a non-empty JSON object of label -> keywords")

        flags = 0 if self.case_sensitive else re.IGNORECASE
        self._patterns = {
            label: re.compile("|".join(re.escape(k) for k in keywords), flags)
            for label, keywords in rules.items()
        }

    async def process_content_item(self, content: Content) -> Content:
        text = self.try_extract_nested_field_from_content(content, self.input_field)
        if text is None:
            raise ValueError(f"{self.id}: field '{self.input_field}' not found")

        tags: List[str] = [label for label, pattern in self._patterns.items() if pattern.search(str(text))]
        content.data[self.output_field] = tags
        content.summary_data[f"{self.id}_tag_count"] = len(tags)

        if self.debug_mode:
            logger.debug(f"{self.id}: {content.id.canonical_id} -> {tags}")
        return content
```

Raising from `process_content_item()` is the right way to report an item failure: `ParallelExecutor` records a
`failed` log entry with the message, and the executor's `fail_pipeline_on_error` decides whether the run fails.
Configuration errors belong in `__init__`, so a bad pipeline fails when it is built rather than mid-run.

Use it in a pipeline after registering it ([below](#registering-in-executor_catalogyaml)):

```yaml
pipeline:
  name: tag-documents
  executors:
    - id: get_content
      type: content_retriever
    - id: extract_pdf
      type: pdf_extractor
    - id: tag
      type: keyword_tagger
      settings:
        input_field: pdf_output.text
        rules: |
          {"ai": ["artificial intelligence", "machine learning"],
           "finance": ["invoice", "payment terms"]}
        fail_pipeline_on_error: false
  execution_sequence: [get_content, extract_pdf, tag]
```

---

## Implementing a BaseExecutor

Implement `process_input()` when the executor needs the whole batch or changes the number of items. Handle both a
single `Content` and a list, and return the same shape (or a list when you split/merge).

```python
"""Compute simple text statistics over one or many content items."""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Union

from agent_framework import WorkflowContext

from contentflow.executors.base import BaseExecutor
from contentflow.models import Content, ExecutorLogEntry

logger = logging.getLogger("contentflow.executors.text_stats")


class TextStatsExecutor(BaseExecutor):
    """
    Add word and character counts for a text field, plus a batch total.

    Configuration (settings dict):
        - input_field (str): Dot path of the text. Default: "text"
        - output_field (str): Field that receives the statistics. Default: "text_stats"
    """

    def __init__(self, id: str, settings: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(id=id, settings=settings, **kwargs)
        self.input_field = self.get_setting("input_field", default="text")
        self.output_field = self.get_setting("output_field", default="text_stats")

    async def process_input(
        self,
        input: Union[Content, List[Content]],
        ctx: WorkflowContext[Union[Content, List[Content]], Union[Content, List[Content]]],
    ) -> Union[Content, List[Content]]:
        items = input if isinstance(input, list) else [input]
        started = datetime.now()
        total_words = 0
        for item in items:
            text = str(self.try_extract_nested_field_from_content(item, self.input_field) or "")
            words = len(text.split())
            total_words += words
            item.data[self.output_field] = {"characters": len(text), "words": words}
        for item in items:
            item.summary_data["batch_total_words"] = total_words
            item.executor_logs.append(ExecutorLogEntry(
                executor_id=self.id, start_time=started, end_time=datetime.now(), status="completed"))
        return input
```

`BaseExecutor` does not write `executor_logs` for you; append an `ExecutorLogEntry` so operators can see the step
in the execution record. If you create new items (as `table_row_splitter` does), give each a new
`ContentIdentifier` with a unique `canonical_id` and `unique_id`, and keep a reference to the parent (for example
in `id.metadata`).

---

## Implementing an InputExecutor

The vault worker uses `InputExecutor.crawl()` to discover content. The current contract (see
[`input_executor.py`](../contentflow-lib/contentflow/executors/input_executor.py) and the source worker) is an
**async generator** that yields `(batch, has_more)` tuples:

- `checkpoint_timestamp` is the start time of the last successful crawl for this pipeline (`None` on the first
  run). Return only items changed after it.
- Yield batches of at most `self.batch_size` `Content` items; `has_more` tells whether another batch follows.
- Yield `(None, False)` when there is nothing to process (the worker records a "no content discovered" execution).
- The worker creates one queue task per yielded batch and saves the new checkpoint after the generator completes.
  If `crawl()` raises, no checkpoint is saved and the next poll retries from the previous checkpoint.

`process_input()` is used when the executor runs as an ordinary step (library or API execution); delegate to
`crawl()`.

```python
"""Discover files in a mounted folder (for example an Azure Files volume)."""

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional, Union

from agent_framework import WorkflowContext

from contentflow.executors.input_executor import InputExecutor
from contentflow.models import Content, ContentIdentifier

logger = logging.getLogger("contentflow.executors.folder_input")


class FolderInputExecutor(InputExecutor):
    """
    Discover files below a folder, filtered by the last checkpoint.

    Configuration (settings dict):
        - root_folder (str): Folder to scan. Required.
        - file_extensions (list | str): List or comma separated text, e.g. ".pdf,.docx". Default: all files
        Also polling_interval_seconds, max_results and batch_size from InputExecutor.
    """

    def __init__(self, id: str, settings: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(id=id, settings=settings, **kwargs)
        self.root_folder = Path(self.get_setting("root_folder", required=True))
        self.file_extensions = {e.lower() for e in self.get_list_setting("file_extensions") or []}

    def _to_content(self, path: Path) -> Content:
        stat = path.stat()
        relative = path.relative_to(self.root_folder).as_posix()
        return Content(id=ContentIdentifier(
            canonical_id=relative,
            unique_id=self.generate_sha1_hash(str(path)),
            source_name=self.id,
            source_type="local_file",
            path=str(path),
            filename=path.name,
            metadata={"size": stat.st_size,
                      "last_modified": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()},
        ))

    async def crawl(
        self, checkpoint_timestamp: Optional[datetime] = None
    ) -> AsyncGenerator[tuple[Optional[List[Content]], Optional[bool]], None]:
        files = sorted(p for p in self.root_folder.rglob("*") if p.is_file()
                       and (not self.file_extensions or p.suffix.lower() in self.file_extensions))
        if checkpoint_timestamp:
            files = [p for p in files
                     if datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc) > checkpoint_timestamp]
        if self.max_results:
            files = files[: self.max_results]
        if not files:
            yield None, False  # nothing new since the checkpoint
            return
        for start in range(0, len(files), self.batch_size):
            batch = [self._to_content(p) for p in files[start:start + self.batch_size]]
            yield batch, start + self.batch_size < len(files)

    async def process_input(
        self,
        input: Union[Content, List[Content]],
        ctx: WorkflowContext[Union[Content, List[Content]], Union[Content, List[Content]]],
    ) -> List[Content]:
        discovered: List[Content] = []
        async for batch, _ in self.crawl():
            discovered.extend(batch or [])
        return discovered
```

Register input executors with `category: "input"` and place them first in vault pipelines; the worker only runs
an `input`-category executor that is an `InputExecutor` subclass. Older documentation describes
`crawl(checkpoint_timestamp, continuation_token)` returning `(items, next_token)`; that signature is not what the
worker calls.

---

## Building on the Azure OpenAI agent executor

For a packaged LLM task, subclass `AzureOpenAIAgentExecutor` and set its `instructions` in `__init__`. The base
class resolves `endpoint` and `deployment_name` from the settings or from `AZURE_OPENAI_ENDPOINT` /
`AZURE_OPENAI_DEPLOYMENT_NAME`, authenticates with the workload identity, retries with backoff, parses JSON when
`parse_response_as_json` is true, and drops request options that a model rejects (for example `temperature` on
reasoning models). The built-in summarizer, entity, sentiment, classifier, PII, keyword, language and translation
executors follow this pattern.

```python
"""Flag risky contract clauses with Azure OpenAI."""

from typing import Any, Dict, Optional

from contentflow.executors.azure_openai_agent_executor import AzureOpenAIAgentExecutor
from contentflow.models import Content
from contentflow.utils.settings_parsing import parse_list_setting


class ClauseRiskExecutor(AzureOpenAIAgentExecutor):
    """
    Configuration (settings dict):
        - risk_areas (list | str): Risk areas as a list or comma separated text.
          Default: liability, termination, payment
        Plus the azure_openai_agent settings except instructions and parse_response_as_json.
    """

    def __init__(self, id: str, settings: Optional[Dict[str, Any]] = None, **kwargs):
        settings = dict(settings or {})
        areas = parse_list_setting(settings.get("risk_areas")) or ["liability", "termination", "payment"]
        settings["instructions"] = (
            "You review contract text. For each of these risk areas: " + ", ".join(areas) + ", "
            'return JSON {"risks": [{"area": str, "severity": "low|medium|high", "quote": str}]}. '
            "Only report risks that are supported by a quote from the text."
        )
        settings["parse_response_as_json"] = True
        settings.setdefault("input_field", "text")
        settings.setdefault("output_field", "clause_risks")
        super().__init__(id=id, settings=settings, **kwargs)

    async def process_content_item(self, content: Content) -> Content:
        content = await super().process_content_item(content)
        result = content.data.get(self.output_field)
        risks = result.get("risks", []) if isinstance(result, dict) else []
        content.summary_data["high_risk_count"] = sum(1 for r in risks if r.get("severity") == "high")
        return content
```

In its catalog entry, do not declare `instructions` (the class sets it) and keep `endpoint`/`deployment_name`
optional so deployments can rely on the environment defaults. Catalog defaults are applied before your
constructor runs, so a catalog default for `output_field` wins over `settings.setdefault(...)`.

---

## Settings

`self.get_setting(key, default=None, required=False, strip=True, unescape=False)`:

- reads `self.settings[key]` (already validated and defaulted by the catalog when created by the registry);
- strips strings; an empty string returns `default` (or raises when `required=True`). Pass `strip=False` for
  values where whitespace matters (separators, delimiters) and `unescape=True` to turn `\n`, `\t`, `\r` and `\\`
  typed as text into the characters;
- raises `ValueError` when `required=True` and the value is `None`;
- resolves a value that is entirely `${ENV_VAR}` or `${keyvault:<name>[/<version>]}` (see
  [placeholders](06-pipeline-authoring.md#variables-secrets-and-placeholders)); nested values are not resolved.

Two helpers read structured values in every shape a pipeline can provide:

| Helper | Accepts | Returns |
|---|---|---|
| `self.get_list_setting(key, default=None, required=False, strip=True, unescape=False, keep_empty=False)` | YAML list, JSON array text, comma-separated text (`\,` is a literal comma with `unescape=True`) | `list` or `None` |
| `self.get_json_setting(key, default=None, required=False, expected=dict)` | YAML mapping, JSON text; `"None"`/`"null"`/empty mean not set | `dict` (or `list`) or `None`; invalid JSON raises `ValueError` |

The same functions are available without an executor instance in `contentflow.utils.settings_parsing`
(`parse_list_setting`, `parse_json_setting`, `unescape_setting`) — useful in an `AzureOpenAIAgentExecutor`
subclass that builds its instructions before calling `super().__init__()`.

Design guidance:

- Read every setting in `__init__` and validate it there.
- Keep catalog types honest: declare list settings as `array` and read them with `get_list_setting()`, and
  mapping settings as `object` (or `string` with a JSON `textarea`) and read them with `get_json_setting()`. The
  web UI renders both as text inputs, so the helpers' acceptance of comma-separated and JSON text matters.
- Use the common names other executors use: `input_field`, `output_field` (dot paths into `content.data`),
  `max_concurrent`, `timeout_secs`, `*_credential_type`, `*_endpoint`.
- Use `self.try_extract_nested_field_from_content(content, "a.b.c")` to read dot paths from `content.data`;
  numeric segments index into lists (`tables.0.data`).
- Release run resources in `async def cleanup(self)` (temporary files, clients); it is called when the run ends.

---

## Credentials and secrets

- Authenticate to Azure with the library helpers in
  [`credential_provider.py`](../contentflow-lib/contentflow/utils/credential_provider.py):
  `get_azure_credential()` (sync) or `await get_azure_credential_async()`. They build a chained credential —
  Azure CLI, then environment variables, then managed identity with `AZURE_CLIENT_ID` (the workload
  user-assigned identity in Container Apps). This is the behavior behind the `default_azure_credential` value
  used by the built-in executors.
- Follow the built-in convention: a `<service>_credential_type` setting with `default_azure_credential`
  (default) or `azure_key_credential`, plus a key setting used only for key auth.
- Name key settings so the secret policy recognises them (`*_api_key`, `*_credential_key`, `*_subscription_key`,
  `*_password`, `*_connection_string`, …). The API then rejects literal values and masks them in responses;
  users must supply `${keyvault:<name>}` or `${ENV_VAR}`.
- Grant the workload identity the least-privilege data-plane role on any new resource your executor calls, and
  add a private endpoint for it in private deployments ([Security](04-security.md),
  [Deployment guide](03-deployment-guide.md)).
- Never put secrets in `content.data`, `summary_data`, log messages or exceptions; those are persisted in
  execution records and logs.

---

## Logging and redaction

- Create a module logger named `contentflow.executors.<module>`; the API and worker configure the `contentflow`
  hierarchy and ship it to Application Insights.
- Log at `INFO` once per batch or significant event; guard verbose output with `if self.debug_mode:`.
- Do not log document text or model responses at `INFO`; they may contain personal data.
- The API and worker attach `SensitiveDataFilter`, which masks bearer tokens, JWTs, SAS signatures,
  `AccountKey=`/`password=` pairs and SSN-like numbers in emitted log lines. It is a safety net, not a licence to
  log secrets. Use `contentflow.utils.redact_text()` when you build error strings from service responses.

---

## Writing results

- Write your main output to `content.data[<output_field>]` and small status values to `content.summary_data`
  (prefix keys with your executor id or name to avoid collisions in fan-in merges).
- Return the same `Content` objects you received (or new ones when splitting). Returning anything else raises
  `TypeError` in the handler.
- Do not modify `content.id` on items you did not create; downstream outputs use it for keys and paths.
- Keep payloads JSON-serialisable; results are stored in Cosmos DB and blob artifacts.

---

## Registering in `executor_catalog.yaml`

The catalog ([`contentflow-lib/executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml)) is the source of
truth for the library registry, the API (`GET /api/executors`), the web UI palette and settings forms, and the
worker. Append an entry under `executor_catalog:`.

```yaml
executor_catalog:
  # ... existing entries ...

  ########################################################
  # Keyword Tagger (custom)
  - id: keyword_tagger
    name: "Keyword Tagger"
    description: "Tag content items with business labels when rule keywords occur in a text field"
    module_path: contentflow.executors.keyword_tagger
    class_name: KeywordTaggerExecutor
    tags: [custom, classification, rules]
    category: "transform"
    version: "1.0"

    settings_schema:
      enabled:
        type: boolean
        title: "Enabled"
        description: "Enable or disable this executor"
        required: false
        default: true
        ui_component: "checkbox"
      condition:
        type: string
        title: "Condition"
        description: "Condition to evaluate for each content item"
        required: false
        default: null
        ui_component: "textarea"
      fail_pipeline_on_error:
        type: boolean
        title: "Fail Pipeline On Error"
        description: "Fail the whole pipeline when an item fails"
        required: false
        default: false
        ui_component: "checkbox"
      debug_mode:
        type: boolean
        title: "Debug Mode"
        description: "Enable debug logging"
        required: false
        default: false
        ui_component: "checkbox"
      input_field:
        type: string
        title: "Input Field"
        description: "Dot path of the text to scan (for example pdf_output.text)"
        required: false
        default: "text"
        ui_component: "input"
      output_field:
        type: string
        title: "Output Field"
        description: "Field that receives the list of labels"
        required: false
        default: "tags"
        ui_component: "input"
      rules:
        type: string
        title: "Rules (JSON)"
        description: "JSON object mapping each label to a list of keywords"
        required: true
        default: null
        ui_component: "textarea"
      case_sensitive:
        type: boolean
        title: "Case Sensitive"
        description: "Match keywords case-sensitively"
        required: false
        default: false
        ui_component: "checkbox"
      max_concurrent:
        type: integer
        title: "Max Concurrent"
        description: "Maximum number of items processed in parallel"
        required: false
        default: 5
        min: 1
        max: 50
        ui_component: "number"
      timeout_secs:
        type: integer
        title: "Timeout (seconds)"
        description: "Timeout per content item"
        required: false
        default: 60
        min: 1
        ui_component: "number"

    ui_metadata:
      icon: "tag"
      description_short: "Rule-based keyword tagging"
      description_long: "Adds a list of business labels to each content item when any of the label's keywords occurs in the configured text field."
```

### Entry fields

| Field | Required | Description |
|---|---|---|
| `id` | Yes | Type name used in pipeline YAML (`type:`). `snake_case`, unique. |
| `name`, `description` | Yes | Display name and description (UI, API). |
| `module_path`, `class_name` | Yes | Import path and class. The class must subclass `BaseExecutor`. |
| `category` | Yes | `input`, `extract`, `transform`, `analyse`, `output`, `document_set`, `control_flow`, … Drives the UI palette; `input` also marks the executor as a vault crawler candidate. |
| `version` | Yes | String. **Bump it on every change to the entry** (see below). |
| `tags` | No | Search and filtering in the UI. |
| `settings_schema` | No | One entry per setting (table below). Include the four common settings so they appear in the UI. |
| `ui_metadata` | No | `icon`, `description_short`, `description_long` — all three required if the block is present. The web UI maps a fixed set of icon names (`download`, `cloud`, `file-text`, `file-spreadsheet`, `scan-text`, `sparkles`, `split`, `table-rows-split`, `brain`, `square`, `tag`, `smile`, `folder`, `shield`, `key`, `globe`, `languages`, `forward`, `text-search`, `cloud-upload`, `map`, `filter`, `link`, `combine`, `repeat`; see [`executorUiMapper.tsx`](../contentflow-web/src/lib/executorUiMapper.tsx)); other names fall back to the category icon. |

### `settings_schema` fields

| Field | Required | Description |
|---|---|---|
| `type` | Yes | `string`, `integer`, `number`, `boolean`, `array`, `object`. Drives validation and coercion (see [validation](06-pipeline-authoring.md#how-settings-are-validated)). |
| `title` | Yes | Label in the UI. |
| `description` | Yes (library model) | Help text/tooltip. |
| `required` | No | Must be supplied in the pipeline, even if a default exists. |
| `default` | No | Applied when the setting is omitted. Keep defaults scalar (string, number, boolean or null): the API's catalog model rejects list/dict defaults and skips the whole entry. |
| `options` | No | Choices for `select`; enforced only when `required: true`. |
| `min`, `max` | No | Numeric range check. |
| `ui_component` | No | `input` (default), `textarea`, `number`, `checkbox`, `select`. Other values (`password`, `json`, `multiselect`) currently render as a text input. |
| `placeholder` | No | Placeholder text (API/UI). |

### The version bump rule

At start-up the API syncs the catalog file into its Cosmos DB `executor_catalog` container, and it **only upserts
an entry when it is new or its `version` differs** from the stored one
([`executor_catalog_service.py`](../contentflow-api/app/services/executor_catalog_service.py)). The UI and
`GET /api/executors` read from Cosmos DB, while pipelines are instantiated from the YAML file in the image. If you
change an entry without bumping `version`, the UI keeps showing the old schema even though the runtime uses the
new one. Increment `version` (for example `1.0` → `1.1`) whenever you change the entry or the settings contract.

---

## Packaging and deployment

1. **Code.** Add the module under `contentflow-lib/contentflow/executors/`. Optionally export the class in
   `contentflow/executors/__init__.py` (the registry imports by `module_path`, so this is not required).
2. **Catalog.** Add the entry to `contentflow-lib/executor_catalog.yaml`. The API, worker and `for_each_content`
   all load this default catalog path, so entries in other files are not visible to deployed pipelines.
3. **Dependencies.** Add Python packages to `contentflow-lib/pyproject.toml` and `contentflow-lib/requirements.txt`.
   OS packages or browsers (for example Playwright's Chromium for `web_scraper`) need a change to
   `contentflow-api/Dockerfile` and `contentflow-worker/Dockerfile`.
4. **Build and deploy.** The API and worker images copy `contentflow-lib` and install it, so rebuild both:

   ```bash
   azd deploy api
   azd deploy worker
   ```

   (or `azd deploy` for all services). The images are built remotely in the workload's Azure Container Registry;
   see the [deployment guide](03-deployment-guide.md) for private-mode considerations.
5. **Access.** Grant the workload identity roles on any new Azure resource, and add network access (private
   endpoint, firewall rule or egress) as required.
6. **Verify.** Check that the executor appears in the UI palette (`GET /api/executors`), then save, approve and
   execute a test pipeline ([governance](06-pipeline-authoring.md#governance-revisions-approval-and-execution)).

---

## Testing

The library uses `pytest` with `asyncio_mode = "auto"` (see
[`contentflow-lib/pyproject.toml`](../contentflow-lib/pyproject.toml)); tests live in
[`contentflow-lib/tests`](../contentflow-lib/tests). Run them with `conda run -n contentflow python -m pytest`
from `contentflow-lib`.

### Unit tests

Instantiate the class directly and call `process_content_item()` (or `process_input(input, ctx=None)`). Direct
construction does not apply catalog defaults, so the class defaults apply (`ParallelExecutor`: `max_concurrent` 5,
`timeout_secs` 300, `continue_on_error` true; `BaseExecutor`: `fail_pipeline_on_error` true — the same default as the
catalog).

```python
import pytest

from contentflow.executors.keyword_tagger import KeywordTaggerExecutor
from contentflow.models import Content, ContentIdentifier


def _content(text: str) -> Content:
    return Content(id=ContentIdentifier(canonical_id="doc-1", unique_id="doc-1"), data={"text": text})


async def test_tags_matching_labels():
    executor = KeywordTaggerExecutor(id="tag", settings={"rules": '{"finance": ["invoice"], "legal": ["contract"]}'})
    result = await executor.process_content_item(_content("Invoice 42 for the services"))
    assert result.data["tags"] == ["finance"]
    assert result.summary_data["tag_tag_count"] == 1


async def test_missing_input_field_raises():
    executor = KeywordTaggerExecutor(id="tag", settings={"rules": {"x": ["y"]}, "input_field": "body"})
    with pytest.raises(ValueError):
        await executor.process_content_item(_content("text"))


async def test_failed_item_is_logged_and_passed_through_when_not_fatal():
    executor = KeywordTaggerExecutor(id="tag", settings={"rules": {"x": ["y"]}, "input_field": "body",
                                                         "fail_pipeline_on_error": False})
    items = await executor.process_input([_content("a"), _content("b")], ctx=None)
    assert [log.status for item in items for log in item.executor_logs] == ["failed", "failed"]


def test_rules_are_required():
    with pytest.raises(ValueError):
        KeywordTaggerExecutor(id="tag", settings={})
```

Patterns used by the existing tests:

- **Service calls:** replace the connector with `unittest.mock.AsyncMock` (see
  [`test_cosmos_db_lookup_executor.py`](../contentflow-lib/tests/test_cosmos_db_lookup_executor.py)).
- **Secrets:** set `AZURE_KEY_VAULT_URL` with `monkeypatch.setenv` and patch the Key Vault cache (see
  [`test_secrets.py`](../contentflow-lib/tests/test_secrets.py)).
- **Files:** use `tempfile` for temp-file inputs (see
  [`test_csv_extractor.py`](../contentflow-lib/tests/test_csv_extractor.py)).

### Pipeline tests

Exercise the catalog entry and the graph together by pointing `PipelineExecutor` at a catalog that contains your
entry (the default catalog once you have added it):

```python
import asyncio

from contentflow.models import Content, ContentIdentifier
from contentflow.pipeline import PipelineExecutor


async def main():
    item = Content(id=ContentIdentifier(
        canonical_id="ai.pdf", unique_id="ai.pdf", source_name="local", source_type="local_file",
        path="contentflow-lib/samples/99-assets/Artificial-Intelligence.pdf", filename="Artificial-Intelligence.pdf"))
    async with PipelineExecutor.from_config_file(
        "tag-documents.yaml", "tag-documents",
        executor_catalog_path="contentflow-lib/executor_catalog.yaml",
    ) as pipeline:
        result = await pipeline.execute([item])
    assert result.status == "completed", result.error
    print(result.content[0].data["tags"])  # ['ai']


asyncio.run(main())
```

For an `InputExecutor`, also iterate `crawl()` directly and assert the batches, the `has_more` flags and the
behavior with a recent `checkpoint_timestamp` (it should yield `(None, False)`).

---

## Checklist

- [ ] Configuration-only options (agent executor, field mapper, conditions, `for_each_content`) ruled out.
- [ ] Right base class; required method implemented; `super().__init__(id=id, settings=settings, **kwargs)` called.
- [ ] All settings read with `get_setting()` and validated in `__init__`; catalog types match what the code expects.
- [ ] Item failures raise from `process_content_item()`; configuration errors raise from `__init__`.
- [ ] Results in `data[<output_field>]`; small status values in `summary_data`; `executor_logs` written for
      `BaseExecutor` subclasses.
- [ ] No per-item state on `self` in `ParallelExecutor` subclasses.
- [ ] Managed identity via the library credential helpers; key settings named so the secret policy applies.
- [ ] Logger `contentflow.executors.<module>`; no secrets or document text at `INFO`.
- [ ] Docstring lists every setting with its default.
- [ ] Catalog entry added to `contentflow-lib/executor_catalog.yaml` with full `settings_schema`, scalar defaults,
      `ui_metadata`, and a bumped `version` on every change.
- [ ] Dependencies added to `pyproject.toml`/`requirements.txt` (and Dockerfiles if needed).
- [ ] Unit tests and a pipeline test pass (`conda run -n contentflow python -m pytest`).
- [ ] RBAC and network access configured for new Azure dependencies.
- [ ] `azd deploy api` and `azd deploy worker` run; executor visible in the UI; test pipeline approved and executed.
