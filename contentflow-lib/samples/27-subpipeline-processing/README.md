# Sample: sub-pipeline processing

`subpipeline_config.yaml` is a **multi-pipeline document** (`pipelines:`): `page_processing` calls `split_pages`
as a sub-pipeline, which turns every PDF page into its own item (`table_row_splitter` on `pdf_output.pages`) and
normalises it; the main pipeline then chunks each page. Without a pipeline name the library runs the pipeline that
no other pipeline uses as a sub-pipeline. Runs locally, no Azure needed (the optional AI step is disabled).

```bash
conda activate contentflow
cd contentflow-lib/samples/27-subpipeline-processing
python subpipeline_example.py
```

For deployed pipelines prefer the `subpipelines:` key inside a `pipeline:` document
([sample 19](../19-sub-pipelines)), which every host accepts.

> **Documentation:** [Sub-pipelines](../../../docs/06-pipeline-authoring.md#subpipeline) ·
> [Control-flow executors](../../../docs/executors/control-flow-and-pipelines.md#sub-pipeline-subpipeline)
