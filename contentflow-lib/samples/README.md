# ContentFlow samples

Runnable examples for the ContentFlow library. Each folder contains a pipeline YAML (current format, validated
against [`executor_catalog.yaml`](../executor_catalog.yaml)) and a script that runs it. Sample documents are in
[`99-assets/`](99-assets/). Scripts write results to an `output/` folder next to them (git-ignored).

> **Documentation:** [Pipeline authoring](../../docs/06-pipeline-authoring.md) ·
> [Executor reference](../../docs/07-executor-reference.md) · [Solution scenarios](../../docs/15-solution-scenarios.md)

## Running a sample

```bash
conda activate contentflow              # see docs/13-local-development.md
cd contentflow-lib/samples
python run_patterns.py                  # the local pattern pipelines below, no Azure needed
cd 19-sub-pipelines && python run.py    # any numbered sample
```

Samples marked *Azure* need the endpoints listed in [`.env.example`](.env.example) (copy it to `.env`), `az login`,
and data-plane roles for your identity (see each executor's prerequisites in the
[Executor reference](../../docs/07-executor-reference.md)). `web_scraper` samples need Chromium
(`playwright install chromium`) and internet access.

## Pattern pipelines (this folder, local)

| File | Shows |
|---|---|
| [`fan_out_fan_in.yaml`](fan_out_fan_in.yaml) | Parallel branches joined with `fan_in_aggregator`; a disabled branch is bypassed |
| [`split_merge.yaml`](split_merge.yaml) | Split a CSV into row items, process each row, merge the rows back and aggregate |
| [`conditional_routing.yaml`](conditional_routing.yaml) | Conditional edges (`to: [{target, condition}]`, `default: true`) into sub-pipelines |
| [`article_processing_subworkflow.yaml`](article_processing_subworkflow.yaml) | Reusable named sub-pipelines declared under `subpipelines:` |
| [`batch_subworkflow_example.yaml`](batch_subworkflow_example.yaml) | `for_each_content` with step conditions, a disabled step and `continue_on_error` |

Run them with [`run_patterns.py`](run_patterns.py) (all, or one by name). Shared helpers for the scripts are in
[`sample_utils.py`](sample_utils.py).

## Numbered samples

| Sample | Shows | Needs |
|---|---|---|
| `00_run`, `01-simple`, `02-batch-processing` | Minimal pipelines and batches with Document Intelligence | Azure |
| `03-pdf-extractor_chunker` | PDF extraction (PyMuPDF) and chunking | Local |
| `04-word-extractor`, `05-powerpoint-extractor`, `11-excel-extractor` | Office extraction | Local |
| `06-ai-analysis/*` | Agent, summarization, entities, sentiment, classification, PII, keywords, language, translation | Azure |
| `07-embeddings` | Embeddings | Azure |
| `08-content-understanding` | Azure Content Understanding analyzers | Azure |
| `09-blob-input` | Blob discovery and retrieval (the vault input pattern) | Azure |
| `10-table-row-splitter`, `12-field-transformation` | Rows, field mapping and selection | Local |
| `13-blob-output-sample` | Blob output | Azure |
| `14-gpt-rag-ingestion` | GPT-RAG ingestion into Azure AI Search | Azure |
| `15-document-analysis` | Parallel AI analysis of blob documents | Azure |
| `16-spreadsheet-pipeline` | One record per worksheet row | Local |
| `17-knowledge-graph` | Knowledge graph JSON with an agent executor | Azure |
| `18-web-scraping` | Playwright scraping, crawling and screenshots | Chromium + internet |
| `19-sub-pipelines` | Nested sub-pipelines declared under `subpipelines:` | Local |
| `20-document-set-static`, `22-document-set-dynamic`, `23-inline-document-set` | Document sets | Local |
| `21-document-set-comparison` | Document set with a sub-pipeline and AI comparison | Azure |
| `27-subpipeline-processing` | Multi-pipeline document; page-level processing in a sub-pipeline | Local |
| `28-advanced-batch` | `for_each_content` with conditions, merge and aggregation | Local |
| `32-parallel-processing` | Parallel AI analysis (fan-out/fan-in) | Azure |
| `44-conditional-routing` | Classifier + conditional edges with a default target | Azure |

The matching end-to-end scenarios (with deployment roles and API calls) are in
[Solution scenarios](../../docs/15-solution-scenarios.md).
