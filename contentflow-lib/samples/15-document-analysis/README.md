# Sample: document analysis

Discovers PDFs in blob storage, extracts them locally (`pdf_extractor`) and runs a summary, entity extraction and
PII detection **in parallel**; `fan_in_aggregator` merges the three branches into one item per document. List
settings such as `entity_types` and `pii_types` are YAML lists (comma-separated text also works).

**Prerequisites:** `AZURE_STORAGE_ACCOUNT_NAME` (PDFs under `content/pdfs/`) and `AZURE_OPENAI_ENDPOINT`
(optionally `AZURE_OPENAI_DEPLOYMENT_NAME`) in `samples/.env`; `az login` with *Storage Blob Data Reader* and
*Azure AI User* (or *Cognitive Services OpenAI User*).

```bash
conda activate contentflow
cd contentflow-lib/samples/15-document-analysis
python run.py
```

> **Documentation:** [Document analysis scenario](../../../docs/15-solution-scenarios.md#3-document-analysis-with-ai-executors) ·
> [AI analysis executors](../../../docs/executors/ai-analysis.md)
