# Sample: blob input

Discovers documents in Azure Blob Storage with `azure_blob_input_discovery` (prefix, extension and date filters,
sorting, `max_results`) and retrieves and extracts them — the input pattern a vault uses. `blob_input_config.yaml`
has three pipelines: basic discovery, filtered discovery and discovery → retrieval → Document Intelligence.

**Prerequisites:** `AZURE_STORAGE_ACCOUNT_NAME` (container `content`) and, for the extraction pipeline,
`AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT` in `samples/.env`; `az login` with *Storage Blob Data Reader* and
*Cognitive Services User*.

```bash
conda activate contentflow
cd contentflow-lib/samples/09-blob-input
python run.py
```

In a vault the worker runs the discovery step on a schedule (`polling_interval_seconds`; when it is not set, the
worker's `DEFAULT_POLLING_INTERVAL_SECONDS`) and queues the discovered batches.

> **Documentation:** [Input executors](../../../docs/executors/input.md) · [Worker and vaults](../../../docs/10-worker-and-vaults.md)
