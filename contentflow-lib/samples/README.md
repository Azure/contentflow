# ContentFlow samples

Runnable examples for the ContentFlow library. Each folder contains a pipeline YAML and a `run.py` (or example
script). Sample documents are in [`99-assets/`](99-assets/).

> **Documentation:** [Pipeline authoring](../../docs/06-pipeline-authoring.md) ·
> [Executor reference](../../docs/07-executor-reference.md) · [Solution scenarios](../../docs/15-solution-scenarios.md)

## Running a sample

```bash
conda activate contentflow
cp .env.example .env          # set the Azure endpoints the sample needs; az login for credentials
cd 01-simple && python run.py
```

Samples that call Azure services need the matching resources and data-plane roles for your identity (see each
executor's prerequisites in the [Executor reference](../../docs/07-executor-reference.md)).

## Index

| Sample | Shows | Status |
|---|---|---|
| `01-simple` | Minimal pipeline | Current |
| `02-batch-processing` | Batch of items | Current |
| `03-pdf-extractor_chunker` | PDF extraction and chunking | Current |
| `04-word-extractor`, `05-powerpoint-extractor`, `11-excel-extractor` | Office extraction | Current |
| `06-ai-analysis/*` | Agent, summarization, entities, sentiment, classification, PII, keywords, language, translation | Current (see the executor reference for list-valued settings) |
| `07-embeddings` | Embeddings | Current |
| `08-content-understanding` | Azure Content Understanding | Current ([scenario](../../docs/15-solution-scenarios.md#4-content-understanding-extraction)) |
| `09-blob-input` | Blob discovery and retrieval | Current |
| `10-table-row-splitter`, `12-field-transformation` | Rows and field mapping | Current |
| `13-blob-output-sample` | Blob output | Current |
| `14-gpt-rag-ingestion` | GPT-RAG ingestion | Partly outdated; use the [scenario](../../docs/15-solution-scenarios.md#1-gpt-rag-ingestion-into-azure-ai-search) |
| `15-document-analysis` | Multi-step AI analysis | Partly outdated; use the [scenario](../../docs/15-solution-scenarios.md#3-document-analysis-with-ai-executors) |
| `16-spreadsheet-pipeline` | Spreadsheet processing | Partly outdated; use the [scenario](../../docs/15-solution-scenarios.md#5-spreadsheet-and-table-processing) |
| `17-knowledge-graph` | Knowledge graph (experimental modules) | Outdated; use the [scenario](../../docs/15-solution-scenarios.md#6-knowledge-graph-extraction) |
| `18-web-scraping` | Playwright scraping | Needs Chromium (`playwright install chromium`) |
| `19-sub-pipelines` | Nested sub-pipelines | Uses `sub-pipeline` (unregistered); use `subpipeline` or `for_each_content` |
| `20`–`23` document sets | Static, comparison, dynamic and inline document sets | Current (`21` uses `sub-pipeline`) ([scenario](../../docs/15-solution-scenarios.md#8-document-set-comparison)) |
| `27-subpipeline-processing`, `28-advanced-batch`, `32-parallel-processing`, `44-conditional-routing` | Earlier workflow formats | Outdated; see [Pipeline authoring](../../docs/06-pipeline-authoring.md) |
