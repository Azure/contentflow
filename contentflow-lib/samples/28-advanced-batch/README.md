# Sample: advanced batch processing

Splits `10-table-row-splitter/sample_data.csv` into one item per record and processes the records with
`for_each_content`: four records at a time with a per-record timeout, step `condition`s that apply a step only to
matching records (`data.employee.salary >= 90000`, `data.employee.department in ['Engineering', 'IT']`),
`continue_on_error` so a failing record does not stop the batch, and a disabled AI step. The records are then
merged into one item (`document_set_collector`) with salary totals (`cross_document_field_aggregator`).
Runs locally, no Azure needed.

```bash
conda activate contentflow
cd contentflow-lib/samples/28-advanced-batch
python batch_processor_example.py
```

> **Documentation:** [for_each_content](../../../docs/executors/control-flow-and-pipelines.md#for-each-content-for_each_content) ·
> [Batching and performance](../../../docs/06-pipeline-authoring.md#batching-concurrency-and-performance) ·
> [Batch scenario](../../../docs/15-solution-scenarios.md#9-batch-and-per-document-processing)
