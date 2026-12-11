# ContentFlow worker

Multi-process engine that runs pipelines continuously for **vaults**. Source workers poll enabled vaults, crawl the
pipeline's input executor from the last checkpoint and enqueue one task per discovered batch; processing workers
dequeue tasks and run the pipeline's processing executors. A small FastAPI app on port 8099 exposes `/health` and
`/status` (internal ingress only).

> **Full documentation:** [Worker and vaults](../docs/10-worker-and-vaults.md) ·
> [Configuration reference](../docs/12-configuration-reference.md#worker-settings) ·
> [Operations](../docs/11-operations.md) · [Local development](../docs/13-local-development.md#run-the-worker)

## Run locally

```bash
conda activate contentflow
cd contentflow-worker
pip install -r requirements.txt
NUM_PROCESSING_WORKERS=2 NUM_SOURCE_WORKERS=1 python main.py
```

Required settings: `COSMOS_DB_ENDPOINT`, `COSMOS_DB_NAME`, `STORAGE_ACCOUNT_WORKER_QUEUE_URL`,
`STORAGE_WORKER_QUEUE_NAME`, `BLOB_STORAGE_ACCOUNT_NAME` (or `AZURE_APP_CONFIG_ENDPOINT` with `contentflow.worker.*`
keys). `NUM_PROCESSING_WORKERS` defaults to 0 in code, so set it explicitly.
