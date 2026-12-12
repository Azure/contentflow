# Sample: spreadsheet pipeline

Extracts `99-assets/retail_store_data.xlsx`, splits the *Sales Overview* worksheet into one item per row
(`table_row_splitter` on `excel_output.tables.1.data` — numeric path segments index into lists), renames the
columns with `field_mapper` and keeps only the record fields with `field_selector`. Runs locally, no Azure needed.

```bash
conda activate contentflow
cd contentflow-lib/samples/16-spreadsheet-pipeline
python run.py        # prints one record per row; writes output/spreadsheet_result.json (git-ignored)
```

> **Documentation:** [Spreadsheet scenario](../../../docs/15-solution-scenarios.md#5-spreadsheet-and-table-processing) ·
> [Transformation executors](../../../docs/executors/transformation.md)
