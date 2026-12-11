# AI analysis executors

These executors send text from each item to an Azure OpenAI deployment (or, for embeddings, an embedding deployment) and write the result back to the item. One general-purpose executor (`azure_openai_agent`) runs any prompt you write; eight specialised executors build a task-specific prompt from their settings; `azure_openai_embeddings` produces vectors.

Back to the [executor reference](../07-executor-reference.md) · Related: [Security](../04-security.md) · [Solution scenarios](../15-solution-scenarios.md)

**Contents**

- [How the AI executors work](#how-the-ai-executors-work)
- [Azure OpenAI Analysis Agent (`azure_openai_agent`)](#azure-openai-analysis-agent-azure_openai_agent)
- [Azure OpenAI Embeddings (`azure_openai_embeddings`)](#azure-openai-embeddings-azure_openai_embeddings)
- [Text Summarizer (`text_summarizer`)](#text-summarizer-text_summarizer)
- [Entity Extraction (`entity_extractor`)](#entity-extraction-entity_extractor)
- [Sentiment Analyser (`sentiment_analyser`)](#sentiment-analyser-sentiment_analyser)
- [Content Classifier (`content_classifier`)](#content-classifier-content_classifier)
- [PII Detector (`pii_detector`)](#pii-detector-pii_detector)
- [Keyword Extractor (`keyword_extractor`)](#keyword-extractor-keyword_extractor)
- [Language Detector (`language_detector`)](#language-detector-language_detector)
- [Content Translator (`content_translator`)](#content-translator-content_translator)
- [Chaining several analyses](#chaining-several-analyses)

## How the AI executors work

`azure_openai_agent` and the eight specialised executors share one implementation (`AzureOpenAIAgentExecutor`, a `ParallelExecutor`). For each item they:

1. Read `data[input_field]` (dot paths such as `pdf_output.text` are supported). A missing field is an error; non-string values are converted with `str()`.
2. Call the chat deployment through the Microsoft Agent Framework `OpenAIChatClient` with the executor's system instructions and the text as the user message. Requests are sent with `store: false`.
3. Write the reply to `data[output_field]` as text, or as a parsed JSON object when JSON parsing is on (the substring from the first `{` to the last `}` is parsed; if that fails the raw text is kept).
4. Set `summary_data.agent_execution_status` (`success`) and `summary_data.response_length`. These keys are shared by every AI executor, so the last one in the chain wins.

**Endpoint and model resolution**

| Setting | Resolution order |
|---|---|
| `endpoint` | The setting → `AZURE_OPENAI_ENDPOINT` (set by a ContentFlow deployment to `https://<foundry-account>.openai.azure.com/`). An unresolved `${VAR}` counts as unset. |
| `deployment_name` | The setting → `AZURE_OPENAI_DEPLOYMENT_NAME` → `gpt-6.1-sol`. Invalid names and deployments of retired models (by default `gpt-4.1`, `gpt-4.1-mini`, `gpt-4.1-nano`; override with the comma-separated `AZURE_OPENAI_RETIRED_DEPLOYMENTS`, empty to disable) fall back to the deployment default with a warning. |

This lets an operator move every pipeline to a new model by changing one environment variable, without editing pipelines. See [Configuration reference](../12-configuration-reference.md).

**Model options and retries.** `temperature` and `max_tokens` are only sent when set. If the model rejects one of them (reasoning models reject `temperature`), the executor drops it and retries automatically. Other failures are retried up to `max_retries` times with exponential backoff (`retry_backoff_seconds` × `retry_backoff_factor`); a 401 response re-creates the client. Text is not truncated: a document larger than the model's context window fails, so chunk long content first (see [Chaining several analyses](#chaining-several-analyses)).

**Specialised executors** build their system prompt from their own settings and **ignore** `instructions`; all except `language_detector` also set JSON parsing themselves. Use `azure_openai_agent` when you need full control of the prompt.

**Azure prerequisites (all AI executors).** An Azure OpenAI chat deployment on a Foundry/AI Services or Azure OpenAI resource. With `credential_type: default_azure_credential` (recommended) the workload identity needs **Azure AI User** (granted by a ContentFlow deployment on its own Foundry account) or **Cognitive Services OpenAI User** on another resource. With `azure_key_credential`, `api_key` must be a secret reference such as `${keyvault:aoai-key}`. In private mode the resource must be reachable through a private endpoint. Item text is sent to the model deployment; choose the deployment type (Global, Data Zone or regional Standard) that matches the customer's data-residency requirements.

## Azure OpenAI Analysis Agent (`azure_openai_agent`)

**Type:** `azure_openai_agent` · **Catalog category:** `analyse` · **Class:** `AzureOpenAIAgentExecutor` (ParallelExecutor) · **Source:** [azure_openai_agent_executor.py](../../contentflow-lib/contentflow/executors/azure_openai_agent_executor.py)

Runs your own system prompt against a text field. Use it for extraction to a custom JSON schema, rewriting, Q&A over a document, compliance checks, or any task the specialised executors do not cover.

**Reads:** `data[input_field]`. **Writes:** `data[output_field]` (text or parsed JSON), `data[<output_field>_agent_full_response]` when `include_full_response`, and `summary_data.agent_execution_status`, `summary_data.response_length`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `instructions` | string | `"You are a helpful AI assistant."` | **yes** | System instructions for the AI agent |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | no | Field containing the input text/query for the agent |
| `output_field` | string | `"agent_response"` | no | Field name for storing the agent response |
| `include_full_response` | boolean | `false` | no | Include full agent response object in output |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. Range: 0.0–2.0. |
| `max_tokens` | integer | — | no | Maximum tokens in response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. Minimum: 16. |
| `parse_response_as_json` | boolean | `false` | no | Attempt to parse agent response as JSON |
| `max_retries` | integer | `3` | no | Maximum number of retries for failed agent executions. Range: 0–5. |
| `retry_backoff_seconds` | integer | `1` | no | Seconds to wait between retries. Minimum: 0. |
| `retry_backoff_factor` | number | `2.0` | no | Factor to multiply backoff time for each retry. Minimum: 1.0. |

**Example — extract a custom JSON schema from contracts**

```yaml
pipeline:
  name: contract-review
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
    - id: review
      type: azure_openai_agent
      settings:
        instructions: |
          You are a contracts analyst. Read the contract and return only JSON:
          {"counterparty": string, "effective_date": "YYYY-MM-DD" | null,
           "term_months": number | null, "auto_renewal": boolean,
           "liability_cap": string | null,
           "risks": [{"clause": string, "severity": "low" | "medium" | "high", "reason": string}]}
          Use null when a value is not stated. Do not invent clauses.
        input_field: pdf_output.text
        output_field: contract_review
        parse_response_as_json: true
        max_tokens: 4000
        max_concurrent: 2
  execution_sequence: [retrieve, extract, review]
```

Result written to the item:

```json
{
  "contract_review": {
    "counterparty": "Fabrikam Ltd",
    "effective_date": "2025-04-01",
    "term_months": 36,
    "auto_renewal": true,
    "liability_cap": "12 months of fees",
    "risks": [{ "clause": "8.2", "severity": "high", "reason": "Unlimited indemnity for IP claims" }]
  }
}
```

**Notes and gotchas**

- Ask for JSON explicitly in the prompt; `parse_response_as_json` only extracts and parses the outermost `{…}` block (top-level arrays are not supported).
- Leave `temperature` empty for reasoning models; leave `max_tokens` empty unless you need a hard cap (reasoning tokens count toward it).
- Prompt text is part of the pipeline definition and goes through revisions and approval like any other change (see [Security](../04-security.md)).

## Azure OpenAI Embeddings (`azure_openai_embeddings`)

**Type:** `azure_openai_embeddings` · **Catalog category:** `analyse` · **Class:** `AzureOpenAIEmbeddingsExecutor` (ParallelExecutor) · **Source:** [azure_openai_embeddings_executor.py](../../contentflow-lib/contentflow/executors/azure_openai_embeddings_executor.py)

Calls the embeddings API once per item for the text at `input_field` and stores the vector.

**Reads:** `data[input_field]` (dot paths supported; empty text is an error). **Writes:** `data[output_field]` (list of floats) and `summary_data.embedding_dimensions`, `embedding_model`, `embedding_status` (`embedding_error` on failure).

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `endpoint` | string | — | **yes** | Azure OpenAI service endpoint URL |
| `deployment_name` | string | — | **yes** | Azure OpenAI embeddings model deployment name (e.g., text-embedding-ada-002) |
| `api_version` | string | `"2024-02-01"` | no | Azure OpenAI API version |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | **yes** | Field containing the text to embed |
| `output_field` | string | `"embedding"` | **yes** | Field name for storing the embedding vector |
| `dimensions` | integer | — | no | Number of dimensions for the embedding (only supported by newer models like text-embedding-3-small/large). Minimum: 1. |
| `max_retries` | integer | `3` | no | Retries on throttling (HTTP 429), server errors (5xx) and connection errors. Range: 0–10. |
| `retry_backoff_seconds` | number | `1` | no | Delay before the first retry; a Retry-After header from the service takes precedence. Delays are capped at 60 seconds. Minimum: 0. |
| `retry_backoff_factor` | number | `2.0` | no | Multiplier applied to the delay for each further retry. Minimum: 1.0. |

**Azure prerequisites:** an embedding deployment. A ContentFlow deployment already deploys one for Content Understanding and exposes its name as `AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT` (model `text-embedding-3-large` by default); you can reuse it. RBAC as for the other AI executors.

**Example — one vector per chunk**

Embeddings work on one field per item, so fan chunks out into their own items first with [`table_row_splitter`](transformation.md#table-row-splitter-table_row_splitter) (the chunk fan-out up to `table_row_splitter` was verified locally).

```yaml
pipeline:
  name: chunk-embeddings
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
        chunk_size: 1200
        chunk_overlap: 150
    - id: one_item_per_chunk
      type: table_row_splitter
      settings:
        table_field: chunks
        table_format: list_of_dicts
        row_id_prefix: chunk
        include_headers: false
    - id: embed
      type: azure_openai_embeddings
      settings:
        endpoint: "${AZURE_OPENAI_ENDPOINT}"
        deployment_name: "${AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT}"
        input_field: row_data.text
        output_field: content_vector
        dimensions: 1536
        max_concurrent: 5
  execution_sequence: [retrieve, extract, chunk, one_item_per_chunk, embed]
```

Each chunk item then carries `data.row_data.text`, `data.row_data.page_number`, `data.content_vector` and a stable `id.unique_id` that you can use as the search key (see [AI Search Index Output](output.md#ai-search-index-output-ai_search_index_output)).

**Notes and gotchas**

- `endpoint` and `deployment_name` are required by the catalog; there is no automatic fallback through the catalog, so reference `${AZURE_OPENAI_ENDPOINT}` explicitly.
- With `default_azure_credential` the client uses a token provider that refreshes the Entra token before it expires, so long runs keep working.
- Throttling (HTTP 429), server errors (5xx) and connection errors are retried up to `max_retries` times with exponential backoff (`retry_backoff_seconds` × `retry_backoff_factor`^n); a `Retry-After`/`retry-after-ms` header from the service takes precedence and every delay is capped at 60 s. Other errors (for example 400 for over-long input) fail the item immediately.
- Text longer than the model's input limit fails; chunk first.
- `dimensions` is only honoured by `text-embedding-3-*` models and must match your index's vector field.

## Text Summarizer (`text_summarizer`)

**Type:** `text_summarizer` · **Catalog category:** `analyse` · **Class:** `SummarizationExecutor` (AzureOpenAIAgentExecutor → ParallelExecutor) · **Source:** [summarization_executor.py](../../contentflow-lib/contentflow/executors/summarization_executor.py)

Produces a plain-text summary. The system prompt is assembled from `summary_length` (`brief` 1–2 sentences, `short` 3–5, `medium` one paragraph, `detailed` several paragraphs), `summary_style`, `preserve_key_facts` and `focus_areas`.

**Reads:** `data[input_field]`. **Writes:** `data[output_field]` (text).

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `summary_length` | string | `"short"` | no | Desired summary length. Options: `brief`, `short`, `medium`, `detailed`. |
| `summary_style` | string | `"paragraph"` | no | Style of the summary output. Options: `bullet_points`, `paragraph`, `abstract`. |
| `focus_areas` | string | — | no | Specific aspects to focus on in the summary |
| `preserve_key_facts` | boolean | `true` | no | Ensure key facts and figures are preserved in summary |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | no | Field containing text to summarize |
| `output_field` | string | `"summary"` | no | Field name for storing the summary |
| `include_full_response` | boolean | `false` | no | Include full agent response object in output |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. Range: 0.0–2.0. |
| `max_tokens` | integer | — | no | Maximum tokens in response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. Minimum: 16. |
| `max_retries` | integer | `3` | no | Maximum number of retries for failed agent executions. Range: 0–5. |
| `retry_backoff_seconds` | integer | `1` | no | Seconds to wait between retries. Minimum: 0. |

**Example — executive summary focused on obligations**

```yaml
pipeline:
  name: policy-summaries
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: word_extractor
    - id: summarize
      type: text_summarizer
      settings:
        input_field: word_output.text
        output_field: executive_summary
        summary_length: medium
        summary_style: bullet_points
        focus_areas: "obligations, deadlines, penalties"
  execution_sequence: [retrieve, extract, summarize]
```

The generated system prompt for these settings is: *"You are an expert text summarizer. Provide a summary in one paragraph (5-8 sentences). Format the summary as bullet points highlighting the main points. Ensure all key facts, figures, and important details are preserved. Focus particularly on: obligations, deadlines, penalties. Maintain objectivity and accuracy in your summaries."*

## Entity Extraction (`entity_extractor`)

**Type:** `entity_extractor` · **Catalog category:** `analyse` · **Class:** `EntityExtractionExecutor` (AzureOpenAIAgentExecutor → ParallelExecutor) · **Source:** [entity_extraction_executor.py](../../contentflow-lib/contentflow/executors/entity_extraction_executor.py)

Extracts named entities of the types you list (plus `custom_entities`) and returns JSON keyed by entity type.

**Reads:** `data[input_field]`. **Writes:** `data[output_field]` — with `output_format: structured`, `{"person": ["…"], "organization": ["…"], …}`; with `include_context: true`, each entity is `{"text": "…", "context": "…"}`. `list` and `text` formats return the model's text (JSON parsing finds nothing to parse).

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `entity_types` | array | `"person,organization,location,date,money,email,phone,url,product,event,quantity,skill,ip-address"` | no | Types of entities to extract, as a list or comma-separated text |
| `output_format` | string | `"structured"` | no | Format for extracted entities. Options: `structured`, `list`, `text`. |
| `include_context` | boolean | `false` | no | Include surrounding text context for each entity |
| `custom_entities` | array | — | no | Additional custom entity types to extract, as a list or comma-separated text |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | no | Field containing text to analyze |
| `output_field` | string | `"entities"` | no | Field name for extracted entities |
| `include_full_response` | boolean | `false` | no | Include full agent response object in output |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. Range: 0.0–2.0. |
| `max_tokens` | integer | — | no | Maximum tokens in response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. Minimum: 16. |
| `max_retries` | integer | `3` | no | Maximum number of retries for failed agent executions. Range: 0–5. |
| `retry_backoff_seconds` | integer | `1` | no | Seconds to wait between retries. Minimum: 0. |

**Example — people, organisations and contract identifiers**

```yaml
pipeline:
  name: entity-mapping
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
    - id: entities
      type: entity_extractor
      settings:
        input_field: pdf_output.text
        entity_types: "person,organization,location,date,money"
        custom_entities: "contract number,policy number"
        include_context: true
  execution_sequence: [retrieve, extract, entities]
```

**Notes:** `entity_types` and `custom_entities` are comma-separated strings. An empty `entity_types` fails executor creation.

## Sentiment Analyser (`sentiment_analyser`)

**Type:** `sentiment_analyser` · **Catalog category:** `analyse` · **Class:** `SentimentAnalysisExecutor` (AzureOpenAIAgentExecutor → ParallelExecutor) · **Source:** [sentiment_analysis_executor.py](../../contentflow-lib/contentflow/executors/sentiment_analysis_executor.py)

Classifies sentiment at document, sentence or aspect level, with optional confidence and emotions, and returns JSON.

**Reads:** `data[input_field]`. **Writes:** `data[output_field]`: `document` → `{"sentiment", "confidence", "explanation"}` (+ `emotions`); `sentence` → `{"sentences": [...], "overall": {...}}`; `aspect` → `{"aspects": {"<aspect>": {...}}, "overall": {...}}`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `granularity` | string | `"document"` | no | Level of sentiment analysis. Options: `document`, `sentence`, `aspect`. |
| `include_confidence` | boolean | `true` | no | Include confidence scores (0-1) for sentiment |
| `include_emotions` | boolean | `false` | no | Identify specific emotions (joy, anger, sadness, etc.) |
| `aspects` | array | — | no | Specific aspects to analyze (for aspect-based sentiment) |
| `scale` | string | `"3-point"` | no | Number of sentiment levels. Options: `3-point`, `5-point`. |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | no | Field containing text to analyze |
| `output_field` | string | `"sentiment"` | no | Field name for sentiment results |
| `include_full_response` | boolean | `false` | no | Include full agent response object in output |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. Range: 0.0–2.0. |
| `max_tokens` | integer | — | no | Maximum tokens in response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. Minimum: 16. |
| `max_retries` | integer | `3` | no | Maximum number of retries for failed agent executions. Range: 0–5. |
| `retry_backoff_seconds` | integer | `1` | no | Seconds to wait between retries. Minimum: 0. |

**Example — aspect-based feedback analysis**

```yaml
pipeline:
  name: survey-sentiment
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: csv
      type: csv_extractor
    - id: responses
      type: table_row_splitter
      settings:
        table_field: csv_output.rows
        table_format: list_of_dicts
    - id: sentiment
      type: sentiment_analyser
      settings:
        input_field: row_data.comment
        granularity: aspect
        aspects: ["price", "delivery", "support"]
        scale: 5-point
        include_emotions: true
  execution_sequence: [retrieve, csv, responses, sentiment]
```

**Notes:** `aspects` must be a YAML list and is only used when `granularity: aspect`.

## Content Classifier (`content_classifier`)

**Type:** `content_classifier` · **Catalog category:** `analyse` · **Class:** `ContentClassifierExecutor` (AzureOpenAIAgentExecutor → ParallelExecutor) · **Source:** [content_classifier_executor.py](../../contentflow-lib/contentflow/executors/content_classifier_executor.py)

Classifies text into the categories you supply, optionally multi-label, with confidence and explanation, and returns JSON. Commonly used to route documents with `condition`.

**Reads:** `data[input_field]`. **Writes:** `data[output_field]`: single-label `{"category", "confidence", "explanation"}`; multi-label `{"categories": [{"name", "confidence"}], "explanation"}`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `categories` | array | — | **yes** | List of categories to classify into (required) |
| `multi_label` | boolean | `false` | no | Allow multiple categories per document |
| `include_confidence` | boolean | `true` | no | Include confidence scores for classifications |
| `category_descriptions` | object | — | no | Optional descriptions for each category |
| `min_confidence` | number | `0.0` | no | Minimum confidence threshold (0-1). Range: 0.0–1.0. |
| `include_explanation` | boolean | `true` | no | Include explanation for classification |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | no | Field containing text to classify |
| `output_field` | string | `"classification"` | no | Field name for classification results |
| `include_full_response` | boolean | `false` | no | Include full agent response object in output |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. Range: 0.0–2.0. |
| `max_tokens` | integer | — | no | Maximum tokens in response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. Minimum: 16. |
| `max_retries` | integer | `3` | no | Maximum number of retries for failed agent executions. Range: 0–5. |
| `retry_backoff_seconds` | integer | `1` | no | Seconds to wait between retries. Minimum: 0. |

**Example — classify, then extract invoices only**

```yaml
pipeline:
  name: classify-and-route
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
        categories: ["invoice", "purchase_order", "contract", "correspondence"]
        category_descriptions:
          invoice: "A request for payment listing amounts due"
          purchase_order: "A buyer's order authorising a purchase"
          contract: "A legally binding agreement with terms and signatures"
          correspondence: "Letters or emails without transactional data"
        min_confidence: 0.6
    - id: invoice_fields
      type: azure_content_understanding_extractor
      settings:
        condition: "data.classification.category == 'invoice' and data.classification.confidence >= 0.6"
        analyzer_id: prebuilt-invoice
  execution_sequence: [retrieve, extract, classify, invoice_fields]
```

**Notes:** `categories` (YAML list) is required; `category_descriptions` is a YAML map. `min_confidence` is an instruction to the model, not a filter applied by the executor — filter downstream with `condition`.

## PII Detector (`pii_detector`)

**Type:** `pii_detector` · **Catalog category:** `analyse` · **Class:** `PIIDetectorExecutor` (AzureOpenAIAgentExecutor → ParallelExecutor) · **Source:** [pii_detector_executor.py](../../contentflow-lib/contentflow/executors/pii_detector_executor.py)

Uses the chat model to find personally identifiable information and, depending on `action`, return the text with PII redacted (`[REDACTED-TYPE]`), masked (`***`) or labelled (`<PII-TYPE>value</PII-TYPE>`).

**Reads:** `data[input_field]`. **Writes:** `data[output_field]` — parsed JSON `{"pii_found": [{"type", "value", "position", "confidence"}], "count"}`; for `redact`/`mask`/`label` also `data[redacted_field]` (from the model's `redacted_text` / `masked_text` / `labeled_text`), and `summary_data.pii_count`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `pii_types` | array | `"name,email,phone,ssn,credit_card,address"` | no | Types of PII to detect, as a list or comma-separated text (name, email, phone, ssn, credit_card, address, date_of_birth, passport, license, ip_address, bank_account) |
| `action` | string | `"detect"` | no | What to do with detected PII. Options: `detect`, `redact`, `mask`, `label`. |
| `include_positions` | boolean | `true` | no | Include character positions of detected PII |
| `confidence_threshold` | number | `0.7` | no | Minimum confidence to report PII (0-1). Range: 0.0–1.0. |
| `custom_patterns` | array | — | no | Custom PII patterns to detect |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | no | Field containing text to analyze |
| `output_field` | string | `"pii_detected"` | no | Field name for PII detection results |
| `redacted_field` | string | `"text_redacted"` | no | Field name for redacted text (if action != detect) |
| `include_full_response` | boolean | `false` | no | Include full agent response object in output |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. Range: 0.0–2.0. |
| `max_tokens` | integer | — | no | Maximum tokens in response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. Minimum: 16. |
| `max_retries` | integer | `3` | no | Maximum number of retries for failed agent executions. Range: 0–5. |
| `retry_backoff_seconds` | integer | `1` | no | Seconds to wait between retries. Minimum: 0. |

**Example — redact before indexing**

```yaml
pipeline:
  name: redact-then-store
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: word_extractor
    - id: pii
      type: pii_detector
      settings:
        input_field: word_output.text
        action: redact
        include_positions: false
        redacted_field: text_redacted
    - id: drop_originals
      type: field_selector
      settings:
        mode: include
        fields: '["text_redacted", "pii_detected.count"]'
  execution_sequence: [retrieve, extract, pii, drop_originals]
```

**Notes and gotchas**

- `pii_types` and `custom_patterns` take a YAML list or comma-separated text (`"email, phone"`). Types with a built-in description (`name`, `email`, `phone`, `ssn`, `credit_card`, `address`, `date_of_birth`, `passport`, `license`, `ip_address`, `bank_account`) get a more precise prompt; other values are passed to the model as given.
- LLM-based detection is probabilistic. For compliance-grade redaction, validate results or use a dedicated PII service such as Azure AI Language PII detection in a [custom executor](../08-custom-executors.md).
- The original text stays in the item until you remove it (see `field_selector` above) — remember outputs and execution results may contain it.

## Keyword Extractor (`keyword_extractor`)

**Type:** `keyword_extractor` · **Catalog category:** `analyse` · **Class:** `KeywordExtractorExecutor` (AzureOpenAIAgentExecutor → ParallelExecutor) · **Source:** [keyword_extractor_executor.py](../../contentflow-lib/contentflow/executors/keyword_extractor_executor.py)

Extracts up to `max_keywords` keywords and/or key phrases, optionally with relevance scores and 2–3 topics, as JSON — useful for tagging, facets and search boosting.

**Reads:** `data[input_field]`. **Writes:** `data[output_field]`: `{"keywords": [{"term", "score"}]}` (or a list of strings when `include_score: false`), plus `"topics": [...]` when `extract_topics`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `max_keywords` | integer | `10` | no | Maximum number of keywords to extract. Range: 1–50. |
| `keyword_type` | string | `"both"` | no | Type of keywords to extract. Options: `single_words`, `phrases`, `both`. |
| `include_score` | boolean | `true` | no | Include relevance scores for keywords |
| `extract_topics` | boolean | `false` | no | Also extract main topics/themes |
| `min_word_length` | integer | `3` | no | Minimum word length for single-word keywords. Range: 1–10. |
| `ranking_method` | string | `"relevance"` | no | How to rank keywords. Options: `relevance`, `frequency`, `importance`. |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | no | Field containing text to analyze |
| `output_field` | string | `"keywords"` | no | Field name for extracted keywords |
| `include_full_response` | boolean | `false` | no | Include full agent response object in output |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. Range: 0.0–2.0. |
| `max_tokens` | integer | — | no | Maximum tokens in response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. Minimum: 16. |
| `max_retries` | integer | `3` | no | Maximum number of retries for failed agent executions. Range: 0–5. |
| `retry_backoff_seconds` | integer | `1` | no | Seconds to wait between retries. Minimum: 0. |

**Example**

```yaml
pipeline:
  name: tag-documents
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
    - id: keywords
      type: keyword_extractor
      settings:
        input_field: pdf_output.text
        max_keywords: 15
        keyword_type: phrases
        extract_topics: true
        ranking_method: importance
  execution_sequence: [retrieve, extract, keywords]
```

## Language Detector (`language_detector`)

**Type:** `language_detector` · **Catalog category:** `analyse` · **Class:** `LanguageDetectorExecutor` (AzureOpenAIAgentExecutor → ParallelExecutor) · **Source:** [language_detector_executor.py](../../contentflow-lib/contentflow/executors/language_detector_executor.py)

Identifies the primary language (or all languages), with optional script and dialect, in the code format you choose.

**Reads:** `data[input_field]`. **Writes:** `data[output_field]` containing the model's JSON answer, for example `{"language": "French", "confidence": 0.98}` or, with `detect_multiple`, `{"languages": [...]}`.

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `detect_multiple` | boolean | `false` | no | Detect multiple languages if present in text |
| `include_confidence` | boolean | `true` | no | Include confidence scores for detected languages |
| `detect_script` | boolean | `false` | no | Identify writing script (Latin, Cyrillic, etc.) |
| `detect_dialect` | boolean | `false` | no | Detect language dialects/variants |
| `min_confidence` | number | `0.5` | no | Minimum confidence threshold (0-1). Range: 0.0–1.0. |
| `iso_format` | string | `"name"` | no | Language code format. Options: `iso-639-1`, `iso-639-3`, `name`. |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | no | Field containing text to analyze |
| `output_field` | string | `"language"` | no | Field name for language detection results |
| `include_full_response` | boolean | `false` | no | Include full agent response object in output |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. Range: 0.0–2.0. |
| `max_tokens` | integer | — | no | Maximum tokens in response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. Minimum: 16. |
| `max_retries` | integer | `3` | no | Maximum number of retries for failed agent executions. Range: 0–5. |
| `retry_backoff_seconds` | integer | `1` | no | Seconds to wait between retries. Minimum: 0. |

**Example — detect, then translate non-English content**

```yaml
pipeline:
  name: detect-language
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: word_extractor
    - id: language
      type: language_detector
      settings:
        input_field: word_output.text
        iso_format: iso-639-1
        detect_script: true
  execution_sequence: [retrieve, extract, language]
```

**Notes:** the model's answer is parsed into an object, so later steps and conditions can use its fields — for example `data.language.language == 'fr'` or `data.language.confidence >= 0.8` (with `detect_multiple: true`: `data.language.languages`).

## Content Translator (`content_translator`)

**Type:** `content_translator` · **Catalog category:** `analyse` · **Class:** `TranslationExecutor` (AzureOpenAIAgentExecutor → ParallelExecutor) · **Source:** [translation_executor.py](../../contentflow-lib/contentflow/executors/translation_executor.py)

Translates text into `target_language`, with a translation style, optional glossary and terms to keep untranslated. Returns plain text.

**Reads:** `data[input_field]`. **Writes:** `data[output_field]` (translated text).

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `target_language` | string | — | **yes** | Target language for translation (required) |
| `source_language` | string | — | no | Source language (auto-detect if not specified) |
| `translation_style` | string | `"natural"` | no | Style of translation. Options: `formal`, `informal`, `technical`, `literal`, `natural`. |
| `preserve_formatting` | boolean | `true` | no | Preserve original text formatting |
| `preserve_terminology` | array | — | no | Terms to not translate (keep in original language) |
| `glossary` | object | — | no | Custom translation glossary (source_term: target_term) |
| `include_source` | boolean | `false` | no | Include original text in output |
| `endpoint` | string | — | no | Azure OpenAI service endpoint URL. Leave empty to use the deployment's default endpoint (AZURE_OPENAI_ENDPOINT). |
| `deployment_name` | string | — | no | Azure OpenAI model deployment name. Leave empty to use the deployment's default model (AZURE_OPENAI_DEPLOYMENT_NAME, or gpt-6.1-sol if unset). Retired models fall back to the default. |
| `credential_type` | string | `"default_azure_credential"` | no | Azure credential type to use for authentication. Options: `default_azure_credential`, `azure_key_credential`. |
| `api_key` | string | — | no | Azure OpenAI API key (if using azure_key_credential) |
| `input_field` | string | `"text"` | no | Field containing text to translate |
| `output_field` | string | `"translated_text"` | no | Field name for translated text |
| `include_full_response` | boolean | `false` | no | Include full agent response object in output |
| `temperature` | number | — | no | Sampling temperature (0.0 to 2.0). Leave empty to use the model default. Not supported by reasoning models (e.g. gpt-6.x); dropped automatically if the model rejects it. Range: 0.0–2.0. |
| `max_tokens` | integer | — | no | Maximum tokens in response. Leave empty to use the model default. Reasoning models count reasoning tokens toward this limit. Minimum: 16. |
| `max_retries` | integer | `3` | no | Maximum number of retries for failed agent executions. Range: 0–5. |
| `retry_backoff_seconds` | integer | `1` | no | Seconds to wait between retries. Minimum: 0. |

**Example — technical translation with a glossary**

```yaml
pipeline:
  name: translate-manuals
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: word_extractor
    - id: translate
      type: content_translator
      settings:
        input_field: word_output.text
        output_field: text_de
        target_language: German
        source_language: English
        translation_style: technical
        preserve_terminology: ["ContentFlow", "Azure", "SKU"]
        glossary:
          purchase order: Bestellung
          invoice: Rechnung
  execution_sequence: [retrieve, extract, translate]
```

**Notes:** `target_language` is required. With `include_source: true` the original text is copied to `data.<output_field>_source` next to the translation. `preserve_terminology` takes a YAML list or comma-separated text; `glossary` a mapping or JSON text. Very long documents may exceed the model's output limit; translate chunks instead.

## Chaining several analyses

AI executors can be chained on the same text; each writes its own `output_field`. Run independent analyses as parallel branches to cut latency, then join them with [`fan_in_aggregator`](control-flow-and-pipelines.md#fan-in-aggregator-fan_in_aggregator):

```yaml
pipeline:
  name: document-insights
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract
      type: pdf_extractor
    - id: summary
      type: text_summarizer
      settings:
        input_field: pdf_output.text
    - id: entities
      type: entity_extractor
      settings:
        input_field: pdf_output.text
    - id: keywords
      type: keyword_extractor
      settings:
        input_field: pdf_output.text
    - id: join
      type: fan_in_aggregator
  edges:
    - from: retrieve
      to: extract
    - from: extract
      to: [summary, entities, keywords]
      type: parallel
    - from: [summary, entities, keywords]
      to: join
      type: join
```

For documents longer than the model context, summarise per chunk with the chunk fan-out pattern shown under [Azure OpenAI Embeddings](#azure-openai-embeddings-azure_openai_embeddings), or apply the AI step per item inside [`for_each_content`](control-flow-and-pipelines.md#for-each-content-for_each_content). Each item costs one model call per AI step; size `max_concurrent` to the deployment's tokens-per-minute quota.
