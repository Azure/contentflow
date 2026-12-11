# Solution scenarios

A catalogue of customer scenarios that ContentFlow addresses, written for architects who need to position,
demo and adapt them. Each scenario gives the business problem, the flow, a pipeline you can paste into the
YAML editor (validated against the executor catalog), the Azure resources and roles it needs, where the
matching sample lives, and how to customise it.

**Contents**

| # | Scenario | Trigger | Key executors |
|---|---|---|---|
| 1 | [GPT-RAG ingestion into Azure AI Search](#1-gpt-rag-ingestion-into-azure-ai-search) | Vault | Document Intelligence, chunker, GPT-RAG document generator, AI Search output |
| 2 | [Multi-format extraction, chunking and embeddings](#2-multi-format-extraction-chunking-and-embeddings) | Vault | PDF/Word/PowerPoint extractors, chunker, row splitter, embeddings |
| 3 | [Document analysis with AI executors](#3-document-analysis-with-ai-executors) | API | Summarizer, entities, PII, classifier |
| 4 | [Content Understanding extraction](#4-content-understanding-extraction) | API or vault | Content Understanding analyzers, field mapper |
| 5 | [Spreadsheet and table processing](#5-spreadsheet-and-table-processing) | API or vault | CSV/Excel extractors, table row splitter, field mapper |
| 6 | [Knowledge graph extraction](#6-knowledge-graph-extraction) | API or vault | Agent executor (JSON), blob output |
| 7 | [Web scraping and monitoring](#7-web-scraping-and-monitoring) | API | Web scraper, summarizer |
| 8 | [Document-set comparison](#8-document-set-comparison) | API | Document-set executors, cross-document comparison |
| 9 | [Batch and per-document processing](#9-batch-and-per-document-processing) | Vault | `for_each_content` |
| 10 | [Conditional routing](#10-conditional-routing) | Any | Classifier, conditional edges, fan-in |

Before you start:

- Pipeline syntax, placeholders and error handling: [Pipeline authoring](06-pipeline-authoring.md).
- Executor settings: [Executor reference](07-executor-reference.md).
- **Vault** pipelines are run by the worker on a schedule (see [Worker and vaults](10-worker-and-vaults.md));
  **API** pipelines are run on demand with `POST /api/pipelines/{id}/execute` after approval (see
  [API reference](09-api-reference.md)).

### Common building blocks

The YAML below relies on resources and environment variables that a standard deployment provides:

| Item | Provided by the deployment | Used for |
|---|---|---|
| Storage account `${BLOB_STORAGE_ACCOUNT_NAME}`, container `content` | Yes; workload identity has *Storage Blob Data Contributor* | Input documents, outputs, execution artifacts (`content/executions/…`) |
| AI Services (Foundry) account: `${AZURE_OPENAI_ENDPOINT}`, chat deployment `${AZURE_OPENAI_DEPLOYMENT_NAME}`, embedding deployment `${AZURE_CONTENT_UNDERSTANDING_EMBEDDING_DEPLOYMENT}`, `${AZURE_CONTENT_UNDERSTANDING_ENDPOINT}` | Yes; workload identity has *Azure AI User* | AI executors, embeddings, Content Understanding |
| Document Intelligence | Use the AI Services account endpoint `https://<ai-services-name>.cognitiveservices.azure.com/`, or your own resource (grant *Cognitive Services User*) | `azure_document_intelligence_extractor` |
| Azure AI Search | **No** — bring your own; grant the workload identity *Search Index Data Contributor* and enable RBAC on the service | `ai_search_index_output` |
| Key Vault `${AZURE_KEY_VAULT_URL}` | Yes; workload identity has *Key Vault Secrets User* | `${keyvault:<name>}` references |

In private deployments, every additional service (AI Search, a separate Document Intelligence resource) needs a
private endpoint and DNS integration in the workload network ([Deployment guide](03-deployment-guide.md)).

Two ways to start a pipeline:

- **Vault-driven:** begin with `azure_blob_input_discovery` followed by `azure_blob_content_retriever`. The worker
  crawls the container and processes new blobs in batches.
- **API-driven:** begin with `content_retriever` configured with `blob_storage_account`; callers pass
  `inputs.content` items such as `{"id": {"container": "content", "path": "inbox/a.pdf"}}`.

---

## 1. GPT-RAG ingestion into Azure AI Search

**Business problem.** A customer wants a chat-with-your-documents assistant (for example the
[GPT-RAG](https://github.com/Azure/GPT-RAG) accelerator) over contracts, policies and manuals that change every
week. They need a governed ingestion pipeline that keeps the search index current without custom code.

```mermaid
flowchart LR
    blob[(Blob container<br/>content/rag/)] --> discover[azure_blob_input_discovery] --> retrieve[azure_blob_content_retriever]
    retrieve --> extract[azure_document_intelligence_extractor<br/>prebuilt-layout, markdown] --> chunk[recursive_text_chunker]
    chunk --> ids[field_mapper<br/>source ids and URL] --> gen[gptrag_search_index_document_generator] --> index[ai_search_index_output<br/>chunks mode]
    index --> search[(Azure AI Search<br/>GPT-RAG index)]
```

```yaml
pipeline:
  name: gpt-rag-ingestion
  description: Extract, chunk and index documents into a GPT-RAG Azure AI Search index
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: content
        prefix: "rag/"
        file_extensions: ".pdf,.docx,.pptx"
        batch_size: 20
        polling_interval_seconds: 900
    - id: retrieve
      type: azure_blob_content_retriever
      settings:
        use_temp_file_for_content: true
    - id: extract
      type: azure_document_intelligence_extractor
      settings:
        doc_intelligence_endpoint: "https://<ai-services-name>.cognitiveservices.azure.com/"
        model_id: prebuilt-layout
        output_format: markdown
        output_field: doc_intell_output
        max_concurrent: 3
    - id: chunk
      type: recursive_text_chunker
      settings:
        input_field: doc_intell_output.text
        output_field: chunks
        chunk_size: 1500
        chunk_overlap: 150
    - id: source_fields
      type: field_mapper
      settings:
        source_id_mappings: |
          {
            "url": "id.canonical_id",
            "metadata_storage_path": "/{id.container}/{id.path}",
            "metadata_storage_name": "{id.filename}"
          }
        copy_mode: copy
    - id: to_search_documents
      type: gptrag_search_index_document_generator
      settings:
        chunk_field: chunks
        content_field: text
        url_field: url
        source_value: blob
        output_field: search_documents
    - id: index
      type: ai_search_index_output
      settings:
        ai_search_account: "<search-service-name>"
        ai_search_index: "<gpt-rag-index-name>"
        index_mode: chunks
        chunk_iterator_field: search_documents
        content_to_index_mappings: |
          {
            "id": "id", "parent_id": "parent_id", "chunk_id": "chunk_id",
            "content": "content", "title": "title", "page": "page",
            "offset": "offset", "length": "length", "url": "url", "filepath": "filepath",
            "metadata_storage_path": "metadata_storage_path",
            "metadata_storage_name": "metadata_storage_name",
            "category": "category", "summary": "summary", "source": "source"
          }
        index_action_type: mergeOrUpload
        batch_size: 100
  execution_sequence: [discover, retrieve, extract, chunk, source_fields, to_search_documents, index]
```

How it works: the generator turns each chunk into a GPT-RAG search document (`id`, `parent_id`, `chunk_id`,
`content`, `title`, `page`, `offset`, `length`, `url`, `filepath`, `metadata_storage_*`, `category`,
`summary`, `source`, plus security and related-file fields); `content_to_index_mappings` maps
*source field → index field* for each item of `search_documents`. The chain from extraction to generated search
documents was verified locally with `pdf_extractor` in place of Document Intelligence.

| Azure resource | Role for the workload identity |
|---|---|
| Storage account (deployment) | Storage Blob Data Contributor (granted) |
| AI Services / Document Intelligence | Azure AI User (granted) or Cognitive Services User on a separate resource |
| Azure AI Search (yours) | Search Index Data Contributor; service API access set to RBAC or *both* |

**Samples.** [`samples/14-gpt-rag-ingestion`](../contentflow-lib/samples/14-gpt-rag-ingestion) (this pipeline with
`samples/.env` variables) and the web UI template *GPT-RAG Document Ingestion* (Content Understanding variant).

**Customise.**

- Vectors: this pipeline does not compute embeddings. If the index requires a vector field, configure an
  AI Search vectorizer/skillset, or split chunks into items and add `azure_openai_embeddings`
  ([scenario 2](#2-multi-format-extraction-chunking-and-embeddings)).
- Security trimming: populate `metadata_security_*` fields with `field_mapper` from blob metadata
  (`id.metadata.blob_metadata.*` when `include_metadata: true`).
- Use `${keyvault:<name>}` with `ai_search_credential_type: azure_key_credential` only if the search service
  cannot use Entra ID.
- Re-indexing a changed blob uses `mergeOrUpload` with deterministic ids; deletions are not propagated — plan a
  periodic clean-up job, or a pipeline with the same mappings and `index_action_type: delete` fed with the items to
  remove.

---

## 2. Multi-format extraction, chunking and embeddings

**Business problem.** A knowledge-management team has a mix of PDF, Word and PowerPoint files and wants
vector-ready chunks without paying for an AI extraction service for born-digital files.

```mermaid
flowchart LR
    discover[azure_blob_input_discovery] --> retrieve[azure_blob_content_retriever]
    retrieve --> pdf[pdf_extractor<br/>.pdf] & word[word_extractor<br/>.docx] & ppt[powerpoint_extractor<br/>.pptx]
    pdf & word & ppt --> merge[fan_in_aggregator] --> text[field_mapper<br/>→ text] --> chunk[recursive_text_chunker]
    chunk --> split[table_row_splitter<br/>one item per chunk] --> embed[azure_openai_embeddings] --> index[ai_search_index_output<br/>document mode]
```

```yaml
pipeline:
  name: multi-format-chunk-embeddings
  description: Extract PDF, Word and PowerPoint locally, chunk, embed each chunk and index it
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: content
        prefix: "kb/"
        file_extensions: ".pdf,.docx,.pptx"
        batch_size: 10
    - id: retrieve
      type: azure_blob_content_retriever
    - id: extract_pdf
      type: pdf_extractor
      settings:
        condition: "id.filename regex_match '(?i)\\.pdf$'"
        extract_images: false
    - id: extract_word
      type: word_extractor
      settings:
        condition: "id.filename regex_match '(?i)\\.docx$'"
    - id: extract_pptx
      type: powerpoint_extractor
      settings:
        condition: "id.filename regex_match '(?i)\\.pptx$'"
        extract_notes: true
    - id: merge
      type: fan_in_aggregator
    - id: unify_text
      type: field_mapper
      settings:
        mappings: |
          {"pdf_output.text": "text", "word_output.text": "text", "pptx_output.text": "text"}
        copy_mode: copy
        fail_on_missing_source: false
    - id: chunk
      type: recursive_text_chunker
      settings:
        input_field: text
        output_field: chunks
        chunk_size: 1200
        chunk_overlap: 150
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
        output_field: embedding
        max_concurrent: 5
    - id: index
      type: ai_search_index_output
      settings:
        ai_search_account: "<search-service-name>"
        ai_search_index: "<index-name>"
        index_mode: document
        add_timestamp: false
        content_to_index_mappings: |
          {
            "id.unique_id": "id",
            "parent_id": "parent_id",
            "row_data.text": "content",
            "row_data.page_number": "page",
            "embedding": "contentVector"
          }
  edges:
    - from: discover
      to: retrieve
    - from: retrieve
      to: [extract_pdf, extract_word, extract_pptx]
      type: parallel
    - from: [extract_pdf, extract_word, extract_pptx]
      to: merge
      type: join
    - from: merge
      to: unify_text
    - from: unify_text
      to: chunk
    - from: chunk
      to: chunk_items
    - from: chunk_items
      to: embed
    - from: embed
      to: index
```

Why the row splitter: `azure_openai_embeddings` embeds one field per `Content` item. `table_row_splitter` turns
each chunk into its own item (`data.row_data.text`, `data.parent_id`, a SHA-1 `id.unique_id` that is a valid
search key), so every chunk gets its own vector and index document. The chain up to the row splitter was
verified locally with the PDFs in `samples/99-assets`.

| Azure resource | Role |
|---|---|
| Storage account | Storage Blob Data Contributor (granted) |
| AI Services (embedding deployment) | Azure AI User (granted) |
| Azure AI Search (yours) | Search Index Data Contributor |

The index needs `id` (key), `parent_id`, `content`, `page` and a vector field `contentVector` whose dimensions
match the embedding model (3,072 for `text-embedding-3-large`, or set `dimensions`).

**Samples.** [`03-pdf-extractor_chunker`](../contentflow-lib/samples/03-pdf-extractor_chunker),
[`04-word-extractor`](../contentflow-lib/samples/04-word-extractor),
[`05-powerpoint-extractor`](../contentflow-lib/samples/05-powerpoint-extractor),
[`07-embeddings`](../contentflow-lib/samples/07-embeddings), and the web UI template *Multi-Format Document
Processing using Python Libraries*.

**Customise.**

- Scanned PDFs and images need OCR: route them to `azure_document_intelligence_extractor` (`prebuilt-read` or
  `prebuilt-layout`) with a `condition`, or use it for all PDFs.
- Use `length_function: tokens` and a smaller `chunk_size` for token-budgeted RAG.
- Write chunks to blob instead of (or as well as) AI Search with `azure_blob_output`
  (`filename_template: "{id.unique_id}.json"`).
- Embedding throughput is bounded by the deployment's TPM; tune `max_concurrent` and the vault `batch_size`.

---

## 3. Document analysis with AI executors

**Business problem.** Operations teams receive reports, claims or correspondence and must triage them: a
summary, the people and organisations involved, whether personal data is present, and the document category —
in seconds instead of minutes of reading.

```mermaid
flowchart LR
    api([POST /execute<br/>inputs.content]) --> retrieve[content_retriever] --> extract[pdf_extractor]
    extract --> sum[text_summarizer] & ent[entity_extractor] & pii[pii_detector] & cls[content_classifier]
    sum & ent & pii & cls --> merge[fan_in_aggregator] --> slim[field_selector] --> save[azure_blob_output]
```

```yaml
pipeline:
  name: document-triage
  description: Summarise, extract entities, detect PII and classify documents on demand
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
    - id: extract
      type: pdf_extractor
    - id: summarize
      type: text_summarizer
      settings:
        input_field: pdf_output.text
        output_field: summary
        summary_length: short
        summary_style: bullet_points
    - id: entities
      type: entity_extractor
      settings:
        input_field: pdf_output.text
        output_field: entities
        entity_types: "person,organization,location,date,money"
        fail_pipeline_on_error: false
    - id: pii
      type: pii_detector
      settings:
        input_field: pdf_output.text
        output_field: pii_detected
        pii_types: "name,email,phone,address"
        action: detect
        fail_pipeline_on_error: false
    - id: classify
      type: content_classifier
      settings:
        input_field: pdf_output.text
        output_field: classification
        categories: [claim, complaint, invoice, contract, other]
        include_explanation: false
    - id: merge
      type: fan_in_aggregator
    - id: slim
      type: field_selector
      settings:
        mode: include
        fields: '["summary", "entities", "pii_detected", "classification"]'
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "triage/${execution.id}/"
        filename_template: "{id.unique_id}.json"
  edges:
    - from: retrieve
      to: extract
    - from: extract
      to: [summarize, entities, pii, classify]
      type: parallel
    - from: [summarize, entities, pii, classify]
      to: merge
      type: join
    - from: merge
      to: slim
    - from: slim
      to: save
```

The AI executors omit `endpoint` and `deployment_name`, so they use `AZURE_OPENAI_ENDPOINT` and
`AZURE_OPENAI_DEPLOYMENT_NAME` from the deployment — model changes do not require pipeline edits. Entity and PII
detection are best-effort here (`fail_pipeline_on_error: false`); summary and classification are mandatory.

Call it (after approval) with:

```http
POST /api/pipelines/<pipeline-id>/execute
Content-Type: application/json

{ "inputs": { "content": [ { "id": { "container": "content", "path": "inbox/claim-0042.pdf" } } ] } }
```

| Azure resource | Role |
|---|---|
| Storage account | Storage Blob Data Contributor (granted) |
| AI Services (chat deployment) | Azure AI User (granted) |

**Samples.** [`06-ai-analysis`](../contentflow-lib/samples/06-ai-analysis) (one folder per AI executor),
[`15-document-analysis`](../contentflow-lib/samples/15-document-analysis) (blob discovery + three parallel
analyses) and [`32-parallel-processing`](../contentflow-lib/samples/32-parallel-processing) (four parallel analyses of a
local PDF). List settings such as `entity_types` and `pii_types` accept YAML lists or comma-separated text.

**Customise.**

- Use `action: redact` (or `mask`) on `pii_detector` and write the redacted text (`redacted_field`) instead of the
  original.
- Add `sentiment_analyser`, `keyword_extractor`, `language_detector` or `content_translator` as further
  branches; each must write its own `output_field`.
- For domain-specific extraction, add an `azure_openai_agent` branch with your `instructions` and
  `parse_response_as_json: true`.
- Field-level confidence and explanations increase tokens; disable what the consumer does not use.

---

## 4. Content Understanding extraction

**Business problem.** A customer wants structured output from complex or multi-modal content — layout-aware
markdown for RAG, or fields from invoices, receipts, IDs and tax forms — using Azure AI Content Understanding's
prebuilt analyzers instead of hand-written prompts.

```mermaid
flowchart LR
    retrieve[content_retriever] --> cu[azure_content_understanding_extractor<br/>analyzer_id] --> mapper[field_mapper<br/>markdown, pages] --> save[azure_blob_output]
```

```yaml
pipeline:
  name: content-understanding-extraction
  description: Analyse documents with a Content Understanding prebuilt analyzer
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
    - id: analyze
      type: azure_content_understanding_extractor
      settings:
        analyzer_id: prebuilt-documentSearch
        output_field: content_understanding_result
        content_understanding_timeout: 120
        max_concurrent: 3
    - id: map_output
      type: field_mapper
      settings:
        mappings: |
          {"content_understanding_result.result.contents.markdown": "markdown"}
        object_mappings: |
          {
            "pages": {
              "page_number": "content_understanding_result.result.contents.pages.pageNumber",
              "content": "content_understanding_result.result.contents.pages.lines.content"
            }
          }
        copy_mode: copy
        list_handling: concatenate
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "cu/${execution.id}/"
        filename_template: "{id.unique_id}.json"
  execution_sequence: [retrieve, analyze, map_output, save]
```

`content_understanding_endpoint` is omitted, so the executor uses `AZURE_CONTENT_UNDERSTANDING_ENDPOINT`. The
deployment also configures the analyzer's completion and embedding model deployments
(`AZURE_CONTENT_UNDERSTANDING_*`); override them per executor with `content_understanding_model_mappings` (JSON).

Analyzers listed in the sample include `prebuilt-documentSearch`, `prebuilt-imageSearch`,
`prebuilt-audioSearch`, `prebuilt-videoSearch`, `prebuilt-layout`, `prebuilt-read`, `prebuilt-invoice`,
`prebuilt-receipt`, `prebuilt-idDocument`, `prebuilt-contract` and US tax forms; see the Content Understanding
documentation for the current list and regional availability.

| Azure resource | Role |
|---|---|
| Storage account | Storage Blob Data Contributor (granted) |
| AI Services (Content Understanding + model deployments) | Azure AI User (granted) |

**Samples.** [`08-content-understanding`](../contentflow-lib/samples/08-content-understanding) and the web UI
templates *Article Summarization*, *Content Understanding & Classification* and *Multi-Format Document
Processing using Azure Content Understanding*.

**Customise.**

- Switch `analyzer_id` to a field-extraction analyzer (for example `prebuilt-invoice`) and map the extracted
  fields from `content_understanding_result.result.contents` with `field_mapper`, then validate them with
  `azure_openai_agent` or `cosmos_db_lookup` (reference data).
- `retrieve_figures: true` adds figure crops under `figures_output_field`.
- Large audio/video files take longer: raise `content_understanding_timeout` and the pipeline `timeout`.

---

## 5. Spreadsheet and table processing

**Business problem.** Finance and operations teams exchange CSV and Excel files (price lists, employee rosters,
store data) that must be normalised into one JSON record per row for downstream systems.

```mermaid
flowchart LR
    retrieve[content_retriever] --> csv[csv_extractor<br/>.csv] & xlsx[excel_extractor<br/>.xlsx]
    csv & xlsx --> merge[fan_in_aggregator] --> rows_csv[table_row_splitter<br/>csv_output.rows] --> rows_xlsx[table_row_splitter<br/>excel_output.tables] --> save[azure_blob_output<br/>one JSON per row]
```

```yaml
pipeline:
  name: spreadsheet-rows
  description: Split CSV and Excel files into one JSON document per row
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
    - id: extract_csv
      type: csv_extractor
      settings:
        condition: "id.filename ends_with '.csv'"
        infer_types: true
    - id: extract_excel
      type: excel_extractor
      settings:
        condition: "id.filename ends_with '.xlsx'"
    - id: merge
      type: fan_in_aggregator
    - id: csv_rows
      type: table_row_splitter
      settings:
        condition: "id.filename ends_with '.csv'"
        table_field: csv_output.rows
        table_format: list_of_dicts
        row_id_prefix: row
    - id: excel_rows
      type: table_row_splitter
      settings:
        condition: "id.filename ends_with '.xlsx'"
        table_field: excel_output.tables
        table_format: word_tables
        has_header: true
        row_id_prefix: row
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "rows/${execution.id}/"
        filename_template: "{id.unique_id}.json"
        content_field: row_data
  edges:
    - from: retrieve
      to: [extract_csv, extract_excel]
      type: parallel
    - from: [extract_csv, extract_excel]
      to: merge
      type: join
    - from: merge
      to: csv_rows
    - from: csv_rows
      to: excel_rows
    - from: excel_rows
      to: save
```

The extraction and row-splitting part was verified locally with
`samples/10-table-row-splitter/sample_data.csv` and `samples/99-assets/sample.xlsx` (49 row items). Each row
item has `data.row_data` (column → value), `data.headers`, `data.row_index`, `data.parent_id` and
`id.metadata.parent_id`.

| Azure resource | Role |
|---|---|
| Storage account | Storage Blob Data Contributor (granted) |

**Samples.** [`10-table-row-splitter`](../contentflow-lib/samples/10-table-row-splitter),
[`11-excel-extractor`](../contentflow-lib/samples/11-excel-extractor),
[`12-field-transformation`](../contentflow-lib/samples/12-field-transformation),
[`16-spreadsheet-pipeline`](../contentflow-lib/samples/16-spreadsheet-pipeline) (one worksheet → one record per row,
runs locally).

**Customise.**

- Excel: `word_tables` treats every table in `excel_output.tables` as one table and uses the **first** table's
  header row for all of them. For workbooks whose sheets have different columns, split one sheet at a time with a
  numeric path segment — `table_field: excel_output.tables.1.data`, `table_format: list_of_lists` (sample 16).
- Rename or reshape columns with `field_mapper` (`mappings`, `case_transform: snake`) and keep only required
  columns with `field_selector` (`mode: include`).
- Enrich each row from reference data with `cosmos_db_lookup`, or validate rows with `azure_openai_agent`
  (`parse_response_as_json: true`).
- Large files: set `max_rows` on the splitter (or the extractor) while testing.

---

## 6. Knowledge graph extraction

**Business problem.** A customer wants to see how people, organisations, products and projects mentioned across
documents relate to each other — for due diligence, expertise location or impact analysis — and to load that
into a graph store.

> [!NOTE]
> [`samples/17-knowledge-graph`](../contentflow-lib/samples/17-knowledge-graph) runs this pattern locally and merges
> the per-document graphs into one graph file. The preview Gremlin executors in the library
> (`knowledge_graph_entity_extractor`, `knowledge_graph_writer`, `knowledge_graph_query`,
> `knowledge_graph_enrichment`) import but are **not registered in the catalog** and are not supported in deployed
> pipelines.

```mermaid
flowchart LR
    retrieve[content_retriever] --> extract[pdf_extractor or Document Intelligence] --> kg[azure_openai_agent<br/>nodes + edges JSON] --> save[azure_blob_output<br/>graph JSON per document]
    save -.-> load[Graph store loader<br/>Cosmos DB for Apache Gremlin, Fabric, …]
```

```yaml
pipeline:
  name: knowledge-graph-extraction
  description: Extract entities and relationships as graph JSON per document
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
    - id: extract
      type: pdf_extractor
    - id: graph
      type: azure_openai_agent
      settings:
        input_field: pdf_output.text
        output_field: graph
        parse_response_as_json: true
        instructions: |
          Extract a knowledge graph from the document.
          Entity types: Organization, Person, Product, Technology, Location, Project, Event.
          Relationship types: works_at, manages, part_of, provides, uses, located_in, collaborates_with, mentions.
          Return only JSON: {"nodes": [{"id": "<type>:<normalised name>", "type": "...", "name": "...",
          "properties": {}}], "edges": [{"source": "<node id>", "target": "<node id>", "type": "...",
          "evidence": "<short quote>"}]}.
          Use only facts stated in the text. Reuse the same node id for the same entity.
        max_tokens: 4000
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "graph/${execution.id}/"
        filename_template: "{id.unique_id}.json"
        content_field: graph
  execution_sequence: [retrieve, extract, graph, save]
```

| Azure resource | Role |
|---|---|
| Storage account | Storage Blob Data Contributor (granted) |
| AI Services (chat deployment) | Azure AI User (granted) |
| Graph store (yours) | Write access for the loader you choose |

**Customise.**

- Keep entity and relationship vocabularies small and domain-specific; deterministic node ids
  (`type:normalised-name`) make merging across documents simple.
- Load into a graph store with a downstream job, or write a custom output executor around
  [`cosmos_gremlin_connector.py`](../contentflow-lib/contentflow/connectors/cosmos_gremlin_connector.py)
  ([Custom executors](08-custom-executors.md)). Use merge (upsert) semantics and track RU consumption.
- For simple entity lists without relationships, `entity_extractor` (with `include_context: true`) is enough; the
  web UI template *Entity & Knowledge Mapping* shows that variant.

---

## 7. Web scraping and monitoring

**Business problem.** Market-intelligence or compliance teams track competitor pages, regulatory notices or
product documentation and want summaries of what is published, captured on demand.

```mermaid
flowchart LR
    api([POST /execute<br/>parameters.start_urls]) --> scrape[web_scraper<br/>Playwright] --> sum[text_summarizer] --> save[azure_blob_output]
```

```yaml
pipeline:
  name: web-monitoring
  description: Scrape pages and summarise their main content
  executors:
    - id: scrape
      type: web_scraper
      settings:
        start_urls: "${inputs.start_urls}"
        link_patterns: "https://www.example.com/news/*"
        follow_links: true
        max_depth: 1
        max_pages: 20
        rate_limit: 0.5
        render_js: true
        selectors: '{"title": "h1", "body": "main", "published": "time@datetime"}'
    - id: summarize
      type: text_summarizer
      settings:
        input_field: web_scraping_output.extracted_fields.body
        output_field: summary
        summary_length: brief
        fail_pipeline_on_error: false
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "web/${execution.id}/"
        filename_template: "{id.unique_id}.json"
  execution_sequence: [scrape, summarize, save]
```

```http
POST /api/pipelines/<pipeline-id>/execute
Content-Type: application/json

{ "inputs": { "content": [], "parameters": { "start_urls": "https://www.example.com/news" } } }
```

The scraper emits one item per page (`id.canonical_id` = URL) with `data.web_scraping_output.url`, `title`,
`extracted_fields` (first match of each CSS selector; `selector@attribute` reads an attribute) and optional
`html`/screenshot fields. `start_urls` and `link_patterns` take YAML lists or comma-separated text; in
`link_patterns`, `*` matches any characters and a pattern without `*` must match the whole URL. `render_js: true`
waits for network idle (up to 15 seconds) so client-rendered content is present.

**Deployment considerations.**

- `web_scraper` needs a Chromium browser in the API (and worker) image
  (`playwright install --with-deps chromium`; see [Packaging and deployment](08-custom-executors.md#packaging-and-deployment)).
- Run it through the API, not a vault: the worker treats `web_scraper` (category `input`) as a crawler and fails
  because it is not an `InputExecutor`. The API rejects `url` keys in `inputs.content.data`, hence the
  `${inputs.start_urls}` parameter.
- Private mode requires outbound internet egress for the target sites through your hub firewall or NAT.
- Respect site terms of use and robots policies; keep `rate_limit` low.

**Samples.** [`18-web-scraping`](../contentflow-lib/samples/18-web-scraping) (single page with screenshot, crawling,
multi-domain patterns, news aggregation, element screenshots; needs Chromium and internet access).

---

## 8. Document-set comparison

**Business problem.** Analysts compare related documents as a set — four quarterly reports, a vendor's
application form plus insurance certificate plus financial statements — and need trends, variances and
inconsistencies across them, not per-document summaries.

```mermaid
flowchart LR
    api([POST /execute<br/>4 reports]) --> init[document_set_initializer<br/>role + order] --> each[for_each_content<br/>retrieve → extract → metrics JSON]
    each --> collect[document_set_collector] --> agg[cross_document_field_aggregator<br/>sum, delta, trend] --> cmp[cross_document_comparison<br/>Azure OpenAI] --> save[azure_blob_output]
```

```yaml
pipeline:
  name: quarterly-report-comparison
  description: Compare a set of quarterly reports with deterministic aggregation and AI analysis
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
    - id: per_report
      type: for_each_content
      settings:
        max_concurrent: 4
        continue_on_error: false
        steps:
          - id: retrieve
            type: content_retriever
            settings:
              blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
          - id: extract
            type: pdf_extractor
          - id: metrics
            type: azure_openai_agent
            settings:
              input_field: pdf_output.text
              output_field: financial_metrics
              parse_response_as_json: true
              instructions: |
                Extract the quarter's financial metrics as JSON with numeric values only:
                {"revenue": number, "net_income": number, "ebitda": number, "profit_margin": number,
                 "headcount": number}. Use null when a metric is not reported.
    - id: collect
      type: document_set_collector
      settings:
        require_complete_set: true
        fields_to_collect: [financial_metrics]
        output_key: document_set
    - id: aggregate
      type: cross_document_field_aggregator
      settings:
        aggregations:
          - field_path: data.financial_metrics.revenue
            operations: [sum, avg, delta, pct_change, trend]
            output_key: revenue_analysis
          - field_path: data.financial_metrics.profit_margin
            operations: [avg, min, max, trend]
            output_key: margin_analysis
    - id: compare
      type: cross_document_comparison
      settings:
        comparison_instructions: |
          You are a financial analyst. Compare the quarters: overall trajectory, revenue and margin trends,
          seasonal patterns, risk indicators and recommendations. Quote the numbers you use.
        comparison_fields: [data.financial_metrics]
        output_format: structured
        variance_threshold_pct: 10.0
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "document-sets/${execution.id}/"
        filename_template: "comparison.json"
  execution_sequence: [init_set, per_report, collect, aggregate, compare, save]
```

The deterministic part (initializer → collector → aggregator) was verified locally with
`samples/99-assets/doc-set`. Output: `data.document_set` (ordered documents with role, order and collected
fields), `data.field_aggregations.aggregations.<output_key>` and `data.cross_document_analysis`.

| Azure resource | Role |
|---|---|
| Storage account | Storage Blob Data Contributor (granted) |
| AI Services (chat deployment) | Azure AI User (granted) |

**Samples.** [`20-document-set-static`](../contentflow-lib/samples/20-document-set-static) (local, no Azure),
[`21-document-set-comparison`](../contentflow-lib/samples/21-document-set-comparison) (AI comparison),
[`22-document-set-dynamic`](../contentflow-lib/samples/22-document-set-dynamic) (one run per folder, orchestrated
by the script), [`23-inline-document-set`](../contentflow-lib/samples/23-inline-document-set)
(`for_each_content`). Sample 21 runs the per-document step as a `subpipeline`.

**Customise.**

- Roles from filenames (`role_mapping`), from metadata (`role_field`) or by order (`input_order`).
- `require_complete_set: true` with `validate_set_size` turns an incomplete pack into a failed run — useful for
  compliance checks.
- One API call is one set (up to `EXECUTION_MAX_CONTENT_ITEMS`, default 100 items). For many sets, call the
  API once per set (sample 22's approach) and use an `Idempotency-Key` per set.

---

## 9. Batch and per-document processing

**Business problem.** A back-office team drops thousands of documents into storage and needs each processed
through several steps reliably: one failed document must not block the rest, and throughput must be bounded to
protect AI quotas.

```mermaid
flowchart LR
    blob[(content/inbox/)] --> discover[azure_blob_input_discovery<br/>batch_size 10] --> q[[Queue: one task per batch]]
    q --> each[for_each_content<br/>retrieve → extract → chunk → summarise<br/>max_concurrent 4] --> save[azure_blob_output]
```

```yaml
pipeline:
  name: inbox-batch-processing
  description: Process every new document in the inbox through a per-document chain
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: content
        prefix: "inbox/"
        file_extensions: ".pdf"
        batch_size: 10
        polling_interval_seconds: 300
    - id: per_document
      type: for_each_content
      settings:
        max_concurrent: 4
        timeout_per_item_secs: 600
        continue_on_error: true
        steps:
          - id: retrieve
            type: azure_blob_content_retriever
          - id: extract
            type: azure_document_intelligence_extractor
            settings:
              doc_intelligence_endpoint: "https://<ai-services-name>.cognitiveservices.azure.com/"
              model_id: prebuilt-layout
          - id: chunk
            type: recursive_text_chunker
            settings:
              input_field: doc_intell_output.text
          - id: summarize
            type: text_summarizer
            settings:
              input_field: doc_intell_output.text
              summary_length: brief
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "processed/{year}/{month}/{day}/"
        filename_template: "{id.unique_id}.json"
  execution_sequence: [discover, per_document, save]
```

How it scales: the worker's source process lists new blobs since the last checkpoint and enqueues one task per
batch of 10; content workers (`NUM_PROCESSING_WORKERS` per replica) take tasks in parallel; inside a task,
`for_each_content` runs four documents at a time. A document that fails is returned with a `failed` log entry
(`continue_on_error: true`) and the batch completes. The per-item chain was verified locally with local
executors.

| Azure resource | Role |
|---|---|
| Storage account (blobs + queue) | Storage Blob Data Contributor, Storage Queue Data Contributor (granted) |
| AI Services / Document Intelligence | Azure AI User (granted) |

**Samples.** [`02-batch-processing`](../contentflow-lib/samples/02-batch-processing),
[`23-inline-document-set`](../contentflow-lib/samples/23-inline-document-set) (`for_each_content`),
[`19-sub-pipelines`](../contentflow-lib/samples/19-sub-pipelines) (nested sub-pipelines),
[`27-subpipeline-processing`](../contentflow-lib/samples/27-subpipeline-processing) (page-level processing in a
sub-pipeline), [`28-advanced-batch`](../contentflow-lib/samples/28-advanced-batch) (`for_each_content` with step
conditions, merge and aggregation) and the root-level
[`batch_subworkflow_example.yaml`](../contentflow-lib/samples/batch_subworkflow_example.yaml) — all run locally.

**Customise.**

- Throughput ≈ worker replicas × `NUM_PROCESSING_WORKERS` × `for_each_content.max_concurrent` × step
  concurrency. Start low and raise it while watching service throttling (HTTP 429) in Application Insights
  ([Operations](11-operations.md)).
- To reuse the per-document chain in several pipelines or branches, declare it under `subpipelines:` and call
  it with a `subpipeline` step ([Pipeline authoring](06-pipeline-authoring.md#subpipeline)); the step after it runs
  once per batch.
- Need per-run grouping instead of polling? Trigger the API with up to 100 items per call.

---

## 10. Conditional routing

**Business problem.** Mixed inbound mail (invoices, contracts, everything else) needs type-specific handling:
extract invoice fields, review contract clauses, and only summarise the rest — without separate pipelines.

```mermaid
flowchart LR
    retrieve[content_retriever] --> extract[pdf_extractor] --> classify[content_classifier]
    classify -- "invoice" --> inv[azure_openai_agent<br/>invoice fields]
    classify -- "contract" --> con[azure_openai_agent<br/>contract review]
    classify -- "otherwise" --> other[text_summarizer]
    inv & con & other --> merge[fan_in_aggregator] --> save[azure_blob_output]
```

```yaml
pipeline:
  name: route-by-document-type
  description: Classify documents and apply type-specific processing
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
    - id: extract
      type: pdf_extractor
    - id: classify
      type: content_classifier
      settings:
        input_field: pdf_output.text
        output_field: classification
        categories: [invoice, contract, other]
        include_explanation: false
    - id: invoice_fields
      type: azure_openai_agent
      settings:
        input_field: pdf_output.text
        output_field: invoice
        parse_response_as_json: true
        instructions: |
          Extract invoice fields as JSON: {"vendor": str, "invoice_number": str, "invoice_date": str,
          "currency": str, "total": number, "line_items": [{"description": str, "amount": number}]}.
    - id: contract_review
      type: azure_openai_agent
      settings:
        input_field: pdf_output.text
        output_field: contract_review
        parse_response_as_json: true
        instructions: |
          Return JSON {"parties": [str], "term": str, "termination": str, "liability_cap": str,
          "risks": [{"clause": str, "severity": "low|medium|high"}]}.
    - id: summary_only
      type: text_summarizer
      settings:
        input_field: pdf_output.text
        output_field: summary
    - id: merge
      type: fan_in_aggregator
    - id: save
      type: azure_blob_output
      settings:
        storage_account_name: "${BLOB_STORAGE_ACCOUNT_NAME}"
        container_name: content
        path_template: "routed/${execution.id}/"
        filename_template: "{id.unique_id}.json"
  edges:
    - from: retrieve
      to: extract
    - from: extract
      to: classify
    - from: classify
      to:
        - target: invoice_fields
          condition: "data.classification.category == 'invoice' and data.classification.confidence >= 0.6"
        - target: contract_review
          condition: "data.classification.category == 'contract'"
        - target: summary_only
          default: true
    - from: [invoice_fields, contract_review, summary_only]
      to: merge
      type: join
    - from: merge
      to: save
```

How routing works: the conditional edges send each item only to the branch whose condition matches; the
`default: true` target receives every item that matches neither condition (including low-confidence invoices).
Every branch receives a list — possibly empty — so the join into `fan_in_aggregator` always completes and each
item ends up with exactly one of `invoice`, `contract_review` or `summary`, without paying for the branches it
skipped. The single-label classifier writes `{"category": ..., "confidence": ...}` to `data.classification`. The
routing mechanics were verified locally with file-type conditions
([`samples/conditional_routing.yaml`](../contentflow-lib/samples/conditional_routing.yaml)).

| Azure resource | Role |
|---|---|
| Storage account | Storage Blob Data Contributor (granted) |
| AI Services (chat deployment) | Azure AI User (granted) |

**Samples.** [`samples/44-conditional-routing`](../contentflow-lib/samples/44-conditional-routing) (this pattern
on local PDFs) and [`samples/conditional_routing.yaml`](../contentflow-lib/samples/conditional_routing.yaml)
(file-type routing into sub-pipelines, no Azure). The web UI template *GPT-RAG Document Ingestion* routes by
`id.metadata.content_type` with step conditions.

**Customise.**

- Route on file type (`id.filename regex_match '(?i)\.pdf$'`), blob metadata
  (`id.metadata.content_type == 'application/pdf'`), language (`data.language.language == 'fr'` after
  `language_detector`) or a confidence threshold (`data.classification.confidence >= 0.8`); group conditions with
  parentheses and `not` ([expression syntax](06-pipeline-authoring.md#expression-syntax)).
- Add a low-confidence branch that writes to a review folder for human-in-the-loop handling.
- Put a longer per-type chain into a [sub-pipeline](06-pipeline-authoring.md#subpipeline) and make it the edge's
  target.
